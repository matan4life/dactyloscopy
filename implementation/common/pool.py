"""A process pool that moves no number, and the scratch directory that lets
a subprocess-driven instrument run inside it.

Three instruments carried their own copy of this, and the copies had
diverged: `noise_floor` sized its pool by `os.cpu_count()`, which reports
the machine and not the share of it a container was given, and collected
every result in a list before folding; `matching` read the affinity mask
but not the cgroup quota; `warp_families` read both and yielded results as
they arrived. This is the last of the three, once, for all of them.

The argument that a pool moves no number is the caller's to make, and every
caller makes it in its own docstring: the work each task does is a pure
function of its input and the frozen binaries, every draw from a random
generator is made in the parent in the order a sequential run makes it, and
results are delivered in task order and merged in task order. What this
module guarantees is the last of those - `pool.imap` delivers in order - and
the escape hatch: with the caller's serial variable set in the environment,
the same tasks run in the parent, one after another, and return the same
bytes, which is the check each caller's record performs.
"""
import multiprocessing
import os

CHUNKS_PER_WORKER = 4    # a chunk is a quarter of the even share of a worker
MAX_CHUNK_SIZE = 32
CGROUP_V2_QUOTA = "/sys/fs/cgroup/cpu.max"
CGROUP_V1_QUOTA = "/sys/fs/cgroup/cpu/cpu.cfs_quota_us"
CGROUP_V1_PERIOD = "/sys/fs/cgroup/cpu/cpu.cfs_period_us"


def run(tasks, function, serial_variable):
    """Yield `function(task)` for each task, in order, from a fork pool when one is
    worth starting and in this process otherwise.

    `serial_variable` names the environment variable that forces the sequential
    path; each instrument has its own, named in its record, so that a reader
    reproducing that record can force it without touching another's.

    Results are yielded as they arrive rather than collected, so the caller
    folds each into its accumulators and the parent never holds more than a
    chunk of them. The chunk is a quarter of a worker's even share, capped
    at thirty-two: the cap binds only once there are more than 128 tasks per
    worker, and above it the tail of a long run is a chunk and not hundreds
    of tasks one worker finishes alone."""
    n_workers = count_workers()
    if n_workers < 2 or len(tasks) < 2 or os.environ.get(serial_variable):
        for task in tasks:
            yield function(task)
        return
    context = multiprocessing.get_context("fork")
    chunk_size = max(1, min(len(tasks) // (n_workers * CHUNKS_PER_WORKER), MAX_CHUNK_SIZE))
    with context.Pool(n_workers) as workers:
        for out in workers.imap(function, tasks, chunksize=chunk_size):
            yield out


def count_workers():
    """How many workers this process may actually run at once.

    `os.cpu_count()` reports the machine, not the share of it a container was
    given, and a pool sized to the machine inside a quota of four cores
    thrashes. The affinity mask catches cpuset and taskset; the cgroup v2 and
    v1 quota files catch `--cpus`. None of this reaches a number - the output
    does not depend on the worker count - so a bad reading costs speed and
    nothing else."""
    n_cpus = _count_affinity_cpus()
    quota_and_period = _read_cgroup_quota()
    if quota_and_period is not None:
        quota, period = quota_and_period
        if quota > 0 and period > 0:
            n_cpus = min(n_cpus, max(1, quota // period))
    return max(1, n_cpus)


def _count_affinity_cpus():
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:
        return os.cpu_count() or 1


def _read_cgroup_quota():
    """(quota, period) from the first cgroup file, v2 then v1, that gives
    them; None when no file does."""
    for path, parse in ((CGROUP_V2_QUOTA, _parse_v2_quota), (CGROUP_V1_QUOTA, _parse_v1_quota)):
        quota_and_period = _read_quota_file(path, parse)
        if quota_and_period is not None:
            return quota_and_period
    return None


def _read_quota_file(path, parse):
    """`parse` applied to the fields of the file at `path`; None when the
    file or its fields cannot be read."""
    try:
        with open(path) as file:
            fields = file.read().split()
    except OSError:
        return None
    try:
        return parse(fields)
    except (OSError, ValueError, IndexError):
        return None


def _parse_v2_quota(fields):
    """None for the quota "max", which sets no limit."""
    if fields[0] == "max":
        return None
    return int(fields[0]), int(fields[1])


def _parse_v1_quota(fields):
    quota = int(fields[0])
    with open(CGROUP_V1_PERIOD) as file:
        return quota, int(file.read())


def make_scratch_directory(work_directory):
    """A directory under `work_directory` that this process owns, named by its pid.

    Tools that write their outputs by fixed names - `mindtct` writes
    `<root>.xyt`, `<root>.min` and six more beside it - cannot share one
    directory between two processes: the second write lands between the
    first's write and read. One directory per process keeps fixed names
    safe, and the caller deletes what it wrote when it is done."""
    directory = os.path.join(work_directory, str(os.getpid()))
    os.makedirs(directory, exist_ok=True)
    return directory
