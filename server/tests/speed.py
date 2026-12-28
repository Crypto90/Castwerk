"""Whether a text can be made so that it stops everybody else."""

import time
from collections.abc import Callable


def explodes(job: Callable[[int], object], size: int) -> bool:
    """Whether `job` takes far more than four times the work for four times the text, as where a pattern begins anew at every sign.
    It counts the work and not the time on the clock: the machine of GitHub is slower, and does other things meanwhile."""

    def work(size: int) -> float:
        tries = []
        for _ in range(2):
            start = time.thread_time()
            job(size)
            tries.append(time.thread_time() - start)
        return min(tries)

    whole = work(size)
    return whole > 4 or whole > 0.02 and whole > 8 * work(size // 4)
