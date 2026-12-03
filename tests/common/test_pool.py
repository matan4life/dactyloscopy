"""The shared process pool, held to the one thing it guarantees: results come
back in task order, from the pool and from the sequential path alike.

Every instrument that uses `pool.run` folds results in task order and says
in its own docstring why its tasks are pure; what none of them can check is
that the pool keeps the order when tasks finish out of it. The tasks below
finish in reverse - the first sleeps longest - so an ordered result is a
result the pool ordered.
"""

import os
import time

import pytest

from implementation.common import pool

SERIAL = "TEST_POOL_SERIAL"
SLEEP_STEP_S = 0.02
N_TASKS = 8


def square_slowly(task):
    index, n_tasks = task
    time.sleep(SLEEP_STEP_S * (n_tasks - index))
    return (index, index * index, os.getpid())


def test_cpus_is_at_least_one_and_at_most_the_machine():
    n_workers = pool.count_workers()
    assert 1 <= n_workers <= (os.cpu_count() or 1)


def test_results_come_back_in_task_order_from_the_pool():
    if pool.count_workers() < 2:
        pytest.skip("one worker: the pool is never started")
    os.environ.pop(SERIAL, None)
    tasks = [(index, N_TASKS) for index in range(N_TASKS)]
    out = list(pool.run(tasks, square_slowly, SERIAL))
    assert [(index, square)
            for index, square, _ in out] == [(index, index * index) for index in range(N_TASKS)]
    assert len({process_id for _, _, process_id in out}) > 1, "no task left this process"


def test_serial_variable_runs_every_task_in_this_process():
    os.environ[SERIAL] = "1"
    try:
        tasks = [(index, N_TASKS) for index in range(N_TASKS)]
        out = list(pool.run(tasks, square_slowly, SERIAL))
    finally:
        del os.environ[SERIAL]
    assert [(index, square)
            for index, square, _ in out] == [(index, index * index) for index in range(N_TASKS)]
    assert {process_id for _, _, process_id in out} == {os.getpid()}


def test_scratch_is_one_directory_per_process(tmp_path):
    directory = pool.make_scratch_directory(str(tmp_path))
    assert os.path.isdir(directory)
    assert os.path.basename(directory) == str(os.getpid())
    assert pool.make_scratch_directory(str(tmp_path)) == directory
