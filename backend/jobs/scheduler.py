"""Background Cron Scheduler + SSE Event Bus for real-time dashboard updates."""

import json
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from backend.config import settings
from backend.jobs.ingestion_job import run_ingestion_job
from backend.jobs.sentiment_job import run_sentiment_job


class PipelineScheduler:
    """Runs periodic ingestion + AI sentiment cron jobs and broadcasts SSE updates."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: threading.Thread = threading.Thread(target=self._loop, daemon=True)
        self._started = False
        self._running_job = False
        self._job_lock = threading.Lock()
        self.last_cycle_at: str = ""
        self.next_cycle_epoch: float = 0.0
        self.cycle_count: int = 0
        self._subscribers: List[queue.Queue] = []
        self._sub_lock = threading.Lock()

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=32)
        with self._sub_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._sub_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def broadcast(self, event_name: str, data: Dict[str, Any]) -> None:
        payload = f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        with self._sub_lock:
            dead = []
            for q in self._subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for d in dead:
                self._subscribers.remove(d)

    def acquire_job_lock(self, blocking: bool = False) -> bool:
        acquired = self._job_lock.acquire(blocking=blocking)
        if acquired:
            self._running_job = True
        return acquired

    def release_job_lock(self) -> None:
        self._running_job = False
        try:
            self._job_lock.release()
        except RuntimeError:
            pass

    def run_full_cycle(self, trigger_source: str = "cron") -> Dict[str, Any]:
        with self._job_lock:
            self._running_job = True
            try:
                ing = run_ingestion_job(trigger_source=trigger_source)
                sent = run_sentiment_job(trigger_source=trigger_source)
                self.last_cycle_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                self.cycle_count += 1
                result = {"ingestion": ing, "sentiment": sent, "completed_at": self.last_cycle_at}
                self.broadcast("market_update", {"trigger": trigger_source, "completed_at": self.last_cycle_at})
                return result
            finally:
                self._running_job = False

    def _loop(self) -> None:
        # Initial startup sync so DB is immediately populated with live real-world data
        try:
            self.run_full_cycle(trigger_source="startup")
        except Exception:
            pass

        while not self._stop_event.is_set():
            interval = settings.cron_interval_seconds
            self.next_cycle_epoch = time.time() + interval
            if self._stop_event.wait(timeout=interval):
                break
            try:
                self.run_full_cycle(trigger_source="cron")
            except Exception:
                pass

    def status(self) -> Dict[str, Any]:
        remaining = max(0, int(self.next_cycle_epoch - time.time())) if self.next_cycle_epoch else 0
        return {
            "active": self._started and not self._stop_event.is_set(),
            "running_now": self._running_job,
            "interval_seconds": settings.cron_interval_seconds,
            "next_run_in_seconds": remaining,
            "last_cycle_at": self.last_cycle_at,
            "cycle_count": self.cycle_count,
            "connected_clients": len(self._subscribers),
        }


scheduler = PipelineScheduler()
