import asyncio
import json

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_factory, engine, init_db
from app.main import app
from app.models import Project, Run, RunEvent, SfsRun, SfsRunEvent, SharedElement
from app.run_manager import run_manager
from app.sfs_manager import sfs_manager

pytestmark = pytest.mark.asyncio
USER = "zhangsan"


@pytest_asyncio.fixture
async def client():
    await init_db()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.post(
            "/api/auth/login", json={"username": USER, "password": "123456"}
        )
        assert login.status_code == 200
        yield client


@pytest.mark.parametrize(
    "path,manager", [("runs", run_manager), ("sfs-runs", sfs_manager)]
)
async def test_idle_streams_release_connections(client, monkeypatch, path, manager):
    async with async_session_factory() as db:
        project = Project(owner_ldap=USER, name="SSE")
        db.add(project)
        await db.flush()
        run = (
            Run(project_id=project.id, user_ldap=USER, prompt="test")
            if path == "runs"
            else SfsRun(project_id=project.id, user_ldap=USER, source="html")
        )
        event_model = RunEvent if path == "runs" else SfsRunEvent
        run.events = [
            event_model(seq=seq, card_type="read", payload_json=json.dumps({"seq": seq}))
            for seq in (1, 2)
        ]
        db.add(run)
        await db.commit()

    # Wait until every generator has finished replay and is waiting for live data.
    count = 4
    waiting = asyncio.Barrier(count + 1)
    subscribe = manager.bus.subscribe

    def observe_subscription(run_id):
        queue = subscribe(run_id)
        get = queue.get

        async def first_get():
            queue.get = get
            await waiting.wait()
            return await get()

        queue.get = first_get
        return queue

    monkeypatch.setattr(manager.bus, "subscribe", observe_subscription)
    checkouts = checkins = 0

    def checkout(*args):
        nonlocal checkouts
        checkouts += 1

    def checkin(*args):
        nonlocal checkins
        checkins += 1

    event.listen(engine.sync_engine, "checkout", checkout)
    event.listen(engine.sync_engine, "checkin", checkin)
    try:
        async with asyncio.timeout(5), asyncio.TaskGroup() as group:
            url = f"/api/{path}/{run.id}/stream?afterSeq=1"
            requests = [group.create_task(client.get(url)) for _ in range(count)]
            await waiting.wait()
            active = checkouts - checkins
            print(
                f"{path}: subscribers={count}, checkout={checkouts}, checkin={checkins}, active={active}"
            )
            for seq in (2, 3):
                manager.bus.publish(run.id, {"event": "trace", "data": {"seq": seq}})
            manager.bus.publish(run.id, {"event": "done", "data": {"run_id": run.id}})
            manager.bus.publish(run.id, None)
        assert checkouts >= count
        assert active == 0
        for request in requests:
            response = request.result()
            assert response.status_code == 200
            lines = response.text.splitlines()
            assert [line for line in lines if line.startswith("event:")] == [
                "event: trace",
                "event: trace",
                "event: done",
            ]
            assert [
                json.loads(line[6:]) for line in lines if line.startswith("data: ")
            ] == [{"seq": 2}, {"seq": 3}, {"run_id": run.id}]
    finally:
        event.remove(engine.sync_engine, "checkout", checkout)
        event.remove(engine.sync_engine, "checkin", checkin)


async def test_concurrent_finalize_kinds_has_one_winner(client, monkeypatch):
    async with async_session_factory() as db:
        project = Project(owner_ldap=USER, name="Concurrent finalize")
        element = SharedElement(
            name="Pending",
            description="",
            image_hash="a" * 64,
            nas_image_path="test.png",
            creator_ldap=USER,
        )
        db.add_all([project, element])
        await db.commit()

    # Synchronize before the conditional UPDATE. For a read-modify-write regression,
    # force both SELECTs to observe the initial value before either request writes.
    barrier = asyncio.Barrier(2)
    execute = AsyncSession.execute

    async def synchronized_execute(self, statement, *args, **kwargs):
        if statement.is_update:
            await barrier.wait()
        result = await execute(self, statement, *args, **kwargs)
        if (
            statement.is_select
            and SharedElement.__table__ in statement.get_final_froms()
        ):
            await barrier.wait()
        return result

    monkeypatch.setattr(AsyncSession, "execute", synchronized_execute)
    url = f"/api/projects/{project.id}/deconstruct/finalize-kinds"
    kinds = ("texture", "control")
    async with asyncio.timeout(5):
        responses = await asyncio.gather(
            *(
                client.post(
                    url,
                    json={"items": [{"element_id": element.id, "element_kind": kind}]},
                )
                for kind in kinds
            )
        )
    assert all(response.status_code == 200 for response in responses)
    results = [response.json() for response in responses]
    async with async_session_factory() as db:
        saved = await db.get(SharedElement, element.id)
    print(f"{kinds}: {results}, stored={saved.element_kind}")
    winner = {"ok": True, "finalized_ids": [element.id]}
    assert results.count(winner) == 1
    assert results.count({"ok": True, "finalized_ids": []}) == 1
    assert saved.element_kind == kinds[results.index(winner)]
