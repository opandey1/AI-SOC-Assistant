"""The browser disables a busy button, but overlapping runs must be safe without it."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from src.console_operation import Operation, OperationContext, Training, Triage

CONTEXT = OperationContext("reviews.db", None, 1)


def test_one_owner_until_the_result_is_shown():
    operation = Operation[Training]()
    ready = Barrier(2, timeout=5)

    def submit(request):
        ready.wait()
        return operation.claim(request)

    attempts = [Training(CONTEXT), Training(CONTEXT)]
    with ThreadPoolExecutor(max_workers=2) as executor:
        started = list(executor.map(submit, attempts))
    assert sum(started) == 1
    winner = attempts[started.index(True)]
    assert operation.current(CONTEXT) is winner
    operation.acknowledge(winner)  # no result yet
    winner.done.set()
    assert not operation.claim(Training(CONTEXT))
    operation.acknowledge(winner)
    assert not operation.claim(winner)
    assert operation.claim(Training(CONTEXT))  # intentional repeat, no time window
    operation.acknowledge(winner)  # an old run cannot release the new request
    assert not operation.claim(Training(CONTEXT))


def test_discarding_a_busy_request_neither_frees_it_nor_resurrects_it():
    operation = Operation[Triage]()
    other = OperationContext("other.db", None, 1)
    first = Triage(CONTEXT, "Dataset row", 0)
    assert operation.claim(first)
    assert operation.current(other) is first
    assert first.discarded
    assert not operation.claim(Triage(other, "JSON record", 0))
    first.done.set()
    assert operation.current(CONTEXT) is None
    assert operation.claim(Triage(CONTEXT, "Live replay", 2))
