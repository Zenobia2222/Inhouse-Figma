import asyncio
import pytest

from app.run_manager import _review_and_controls
from app.schemas import AttachedElementSnapshot


@pytest.mark.asyncio
async def test_independent_checks_overlap_and_wait_for_both():
    # Neither can finish sequentially. Check result order even if controls finish first.
    ready = asyncio.Event()
    done = asyncio.Event()

    async def critic():
        ready.set()
        await done.wait()
        return 'visual'

    async def controls():
        await ready.wait()
        done.set()
        return 'controls'

    assert await asyncio.wait_for(_review_and_controls(critic(), controls()), 3) == ['visual','controls']


@pytest.mark.asyncio
@pytest.mark.parametrize('cancel', [False, True])
async def test_no_check_outlives_its_candidate(cancel):
    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def review():
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    async def controls():
        await started.wait()
        if cancel:
            await asyncio.Event().wait()
        raise ValueError('reject')

    task = asyncio.create_task(_review_and_controls(review(), controls()))
    await asyncio.wait_for(started.wait(), 2)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else ValueError):
        await task
    assert cleaned.is_set()


def test_reference_snapshot_roundtrip():
    snapshot = AttachedElementSnapshot(element_id='ref', source='reference_design',
        name='Design', viewport_width=375, viewport_height=812)
    loaded = AttachedElementSnapshot.model_validate_json(snapshot.model_dump_json())
    assert (loaded.viewport_width,loaded.viewport_height)==(375,812)
    assert AttachedElementSnapshot(element_id='old',name='Legacy').viewport_width is None
