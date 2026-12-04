"""Gateway routing: a message one ECU receives on a bus and sends again on another bus.

The same physical ECU can carry a different node name on each bus (``IVC_P`` on the
powertrain bus, ``IVC_D`` on the diagnostic bus). Routing pairs join those names into
one ECU. A message is a routed copy when, on the same baseline side, another DBC file
has a message with the same name that a node of the ECU receives, and the ECU sends
this one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from .models import Change, ComparisonResult, DbcDatabase, Message, RoutedMessage, RoutingPair
from .parser import UNDEFINED_NODE


def normalize_routing_pairs(pairs: Iterable[Iterable[str]]) -> tuple[RoutingPair, ...]:
    """Validate pairs and return them sorted, each as (smaller, larger), without duplicates."""
    if isinstance(pairs, (str, bytes, dict)):
        raise ValueError("Routing pairs must be a list of node pairs")
    normalized = set()
    for pair in pairs:
        if not isinstance(pair, (list, tuple)):
            raise ValueError("Each routing pair must be a list of two ECU node names")
        items = tuple(pair)
        if len(items) != 2 or any(not isinstance(node, str) or not node.strip() for node in items):
            raise ValueError("Routing pairs must contain two non-empty ECU node names")
        first, second = (node.strip() for node in items)
        if first == second:
            raise ValueError(f"Routing pair joins a node with itself: {first}")
        normalized.add((min(first, second), max(first, second)))
    return tuple(sorted(normalized))


def routing_groups(pairs: Iterable[RoutingPair]) -> dict[str, frozenset[str]]:
    """Join paired nodes transitively: A-B and B-C make one ECU {A, B, C}."""
    parent: dict[str, str] = {}

    def root(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for first, second in pairs:
        parent[root(first)] = root(second)
    members: dict[str, set[str]] = {}
    for node in parent:
        members.setdefault(root(node), set()).add(node)
    return {node: frozenset(members[root(node)]) for node in parent}


def find_routed_messages(
    side: str, databases: Mapping[str, DbcDatabase], pairs: Iterable[RoutingPair],
) -> dict[tuple[str, str], RoutedMessage]:
    """Return the routed copies of one baseline side, keyed by (DBC path, message name)."""
    groups = routing_groups(pairs)

    def ecu(node: str) -> frozenset[str]:
        return groups.get(node, frozenset((node,)))

    received: dict[str, list[tuple[str, str]]] = {}  # message name -> (DBC path, receiving node)
    for path, database in sorted(databases.items()):
        for message in database.messages.values():
            for node in sorted(_receivers(message)):
                received.setdefault(message.name, []).append((path, node))

    routed: dict[tuple[str, str], RoutedMessage] = {}
    for path, database in sorted(databases.items()):
        for message in database.messages.values():
            senders = _transmitters(message)
            for source_path, receiver in received.get(message.name, ()):
                if source_path == path:
                    continue
                sender = next((node for node in sorted(senders) if node in ecu(receiver)), None)
                if sender is not None:
                    routed[(path, message.name)] = RoutedMessage(
                        side, path, message.name, source_path, receiver, sender,
                    )
                    break
    # Copies that route into each other leave no original: keep them all rather than hide the change.
    copies: dict[str, int] = {}
    for database in databases.values():
        for name in database.messages:
            copies[name] = copies.get(name, 0) + 1
    hidden: dict[str, int] = {}
    for _, name in routed:
        hidden[name] = hidden.get(name, 0) + 1
    return {key: item for key, item in routed.items() if hidden[key[1]] < copies[key[1]]}


def apply_routing_filter(
    result: ComparisonResult,
    old_routed: Mapping[tuple[str, str], RoutedMessage],
    new_routed: Mapping[tuple[str, str], RoutedMessage],
    pairs: tuple[RoutingPair, ...],
) -> ComparisonResult:
    """Drop message and signal rows whose parent message is a routed copy on every side it exists.

    A row stays when only one side is routed: the routing changed and the user must see it.
    """

    def routed(change: Change) -> bool:
        if change.file_pair_paths is None:
            return False
        old_path, new_path = change.file_pair_paths
        sides = [
            (old_routed, old_path, change.old_message),
            (new_routed, new_path, change.new_message),
        ]
        present = [(table, path, message) for table, path, message in sides if message is not None]
        return bool(present) and all((path, message.name) in table for table, path, message in present)

    hidden = {
        (change.file_pair_paths, _name(change.old_message), _name(change.new_message))
        for change in (*result.message_changes, *result.signal_changes)
        if change.change_type != "Unchanged" and routed(change)
    }
    return replace(
        result,
        message_changes=[change for change in result.message_changes if not routed(change)],
        signal_changes=[change for change in result.signal_changes if not routed(change)],
        ignore_routed=True,
        routing_pairs=pairs,
        routed_messages=sorted([*old_routed.values(), *new_routed.values()]),
        routed_messages_ignored=len(hidden),
    )


def _name(message: Message | None) -> str:
    return "" if message is None else message.name


def _receivers(message: Message) -> set[str]:
    return {node for signal in message.signals.values() for node in signal.receivers} - {"", UNDEFINED_NODE}


def _transmitters(message: Message) -> set[str]:
    return {node.strip() for node in message.transmitter.split(",")} - {"", UNDEFINED_NODE}
