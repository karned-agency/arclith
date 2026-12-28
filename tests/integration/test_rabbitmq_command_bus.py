from __future__ import annotations

import os
import json
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import pytest

from arclith.adapters.bidirectional.rabbitmq import RabbitMQCommandBus
from arclith.adapters.outbound.console.logger import ConsoleLogger
from arclith.application.command_bus import CommandDispatcher
from arclith.domain.ports.inbound.command_bus import CommandHandler
from arclith.infrastructure.config import RabbitMQCommandBusSettings

pytestmark = pytest.mark.skipif(
    not os.getenv("ARCLITH_RABBITMQ_URL"),
    reason="ARCLITH_RABBITMQ_URL non configure",
)


class RecordingHandler(CommandHandler):
    command_type = "todo.create"

    def __init__(self) -> None:
        self.payloads: list[Mapping[str, Any]] = []

    async def handle(
        self, payload: Mapping[str, Any], headers: Mapping[str, str]
    ) -> None:
        self.payloads.append(payload)


@pytest.mark.parametrize("message_format", ["envelope", "json"])
async def test_rabbitmq_command_bus_smoke(message_format) -> None:
    aio_pika = pytest.importorskip("aio_pika")
    suffix = uuid4().hex
    settings = RabbitMQCommandBusSettings(
        url=os.environ["ARCLITH_RABBITMQ_URL"],
        exchange=f"arclith.tests.commands.{suffix}",
        queue=f"arclith.tests.commands.{suffix}",
        routing_key="todo.create",
        message_format=message_format,
        dead_letter_exchange=f"arclith.tests.commands.{suffix}.dlx",
        dead_letter_routing_key=f"commands.{suffix}.dead",
        durable=False,
    )
    handler = RecordingHandler()
    dispatcher = CommandDispatcher([handler])
    bus = RabbitMQCommandBus(settings, ConsoleLogger())

    await bus.connect()
    try:
        await bus.publish(
            "todo.create", {"title": "smoke", "payload": {"operation": "create"}}
        )
        assert bus._queue is not None
        message = await bus._queue.get(timeout=5)
        if message_format == "json":
            assert json.loads(message.body) == {
                "title": "smoke",
                "payload": {"operation": "create"},
            }
        await bus.handle_message(message, dispatcher)
        if message_format == "json":
            direct_event = {
                "event_type": "todo.create",
                "payload": {"operation": "create"},
            }
            await bus._exchange.publish(
                aio_pika.Message(body=json.dumps(direct_event).encode()),
                routing_key="todo.create",
            )
            message = await bus._queue.get(timeout=5)
            await bus.handle_message(message, dispatcher)
    finally:
        if bus._queue is not None:
            await bus._queue.delete(if_unused=False, if_empty=False)
        if bus._exchange is not None:
            await bus._exchange.delete(if_unused=False)
        if bus._channel is not None:
            await bus._channel.exchange_delete(settings.dead_letter_exchange)
        await bus.close()

    assert handler.payloads[0] == {"title": "smoke", "payload": {"operation": "create"}}
    if message_format == "json":
        assert handler.payloads[1] == direct_event
