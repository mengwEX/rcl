"""Bound the lifetime of HumanoidBench replay workers that load native mesh assets."""

import multiprocessing as mp


def batches_per_worker(soft_limit):
    # A new H1Hand environment retained 76 OBJ handles here even after close and gc.collect().
    # Leave room for IPC, libraries and rendering. Each job opens at most one environment.
    if soft_limit < 0:
        return 32
    return max(1, min(32, (soft_limit-256)//128))


def physics_pool(workers):
    """Use imap with one environment per job. Process exit releases native resources."""
    import resource

    soft_limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    return mp.get_context("spawn").Pool(workers, maxtasksperchild=batches_per_worker(soft_limit))
