from collections.abc import Callable
from typing import Any

from .datatypes import Batch, Function, Task
from .persistentscheduler import PersistentScheduler
from .priorityqueue import PriorityQueue



# SCHEDULER
class ForkJoinScheduler(PersistentScheduler):
    """Runs one batch (the tasks of one key from one step) at a time and waits for all of them before the next step"""

    def __init__(self, functions: dict[str, Function], onExit: Callable[[str, Any], None], log: Callable[..., None]) -> None:
        super().__init__(functions, onExit, log)
        # The batches that wait for their turn
        self.batches = PriorityQueue[Batch](self.depth)
        # The batches that are still being collected: the new tasks of the current step by their key
        self.pending: dict[str, Batch] = {}

    def enqueue(self, key: str, task: Task, priority: int) -> None:
        """Does not let the task run yet, only collects it into the batch of its key"""
        if key in self.pending:
            self.pending[key].tasks.append(task)
        else:
            self.pending[key] = Batch(key, [task])

    def flush(self) -> None:
        """The step is over: the collected batches go to the waiting ones, with the priority of their function"""
        for batch in self.pending.values():
            self.batches.register(batch, self.functions[batch.key].priority)
        self.pending.clear()

    def run(self) -> None:
        """Runs one invocation batch by batch, always the waiting batch with the highest priority next"""
        try:
            self.flush()
            while (batch := self.batches.pop()) is not None:
                # Fork: every task of the batch may run, on as many workers as allowed
                for task in batch.tasks:
                    self.queue.register(task, 0)
                # Join: waits for all of them, the tasks they produce are only collected meanwhile
                self.drain()
                self.flush()
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Drops the batches that did not run, then the cleanup of the persistent scheduler"""
        self.batches.clear()
        self.pending.clear()
        super().shutdown()
