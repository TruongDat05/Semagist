"""Public lifecycle events for operations actually performed by the agent."""
from contextlib import contextmanager
import time


@contextmanager
def operation(on_event, state, message, *, operation_id=None, completed=None):
    started = time.monotonic()
    def emit(phase, detail):
        if on_event:
            on_event({'type': 'activity', 'state': state, 'phase': phase,
                      'operation_id': operation_id or state, 'message': detail,
                      'duration_ms': round((time.monotonic() - started) * 1000) if phase != 'started' else None})

    emit('started', message)
    try:
        yield
    except BaseException:
        emit('failed', 'Interrupted before completion.')
        raise
    else:
        emit('completed', completed() if completed else message)
