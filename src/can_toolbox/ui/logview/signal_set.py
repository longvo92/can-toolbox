"""What the Graphics window shows: signals, the groups they sit in and their colours.

Plain model objects. The tree view and the plots both read this; neither owns it,
and nothing here imports a widget.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QObject, Signal

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE, LAYOUT_SEPARATE, LAYOUTS, YRange

MAX_COLORS = 16
# While a measurement runs, a Graphics page draws at most this many signals (see SignalSet.limit): every tick is
# decoded and drawn on the GUI thread. A log that is open has no cap; its lanes scroll.
MAX_SIGNALS = 20


@dataclass(eq=False)
class Entry:
    """One plotted signal: its colour is fixed when it is added.

    Compared by identity: two entries of the same signal would otherwise be the
    same object to a list, and the panel moves entries around by reference.
    """

    ref: SignalRef
    color_index: int
    visible: bool = True
    # The Y range of the signal's own lane; not used while its group draws one lane.
    y_range: YRange = YRange()


@dataclass(eq=False)
class Group:
    """A named lane group. A signal belongs to exactly one group, or to none."""

    name: str
    entries: list[Entry] = field(default_factory=list)
    expanded: bool = True
    layout: str = LAYOUT_SEPARATE
    # The Y range of the group's lane while its layout is one lane.
    y_range: YRange = YRange()


@dataclass(frozen=True, eq=False)
class Lane:
    """One plot of the graph: a signal of its own, or the visible signals of a one-lane group."""

    owner: Entry | Group          # what the lane's Y range and menu belong to
    entries: tuple[Entry, ...]    # in list order; never empty

    @property
    def y_range(self) -> YRange:
        return self.owner.y_range


@dataclass(frozen=True, eq=False)
class Removal:
    """What one :meth:`SignalSet.delete` took out: the objects themselves, with the places they had.

    Positions ascend (per owner for the signals), so putting them back in order rebuilds the list.
    """

    groups: tuple[tuple[int, Group], ...]                    # a deleted group keeps the signals it had
    entries: tuple[tuple[Group | None, int, Entry], ...]     # deleted on their own; None = no group
    selected: tuple[Entry, ...]                              # those of either that were selected


class SignalSet(QObject):
    """Groups and loose signals, in display order.

    ``changed`` fires whenever the contents, the order, a colour or a
    visibility flag changes, so the panel and the graph can redraw.
    ``selection_changed`` fires on its own for a plot mode selection, because
    rebuilding the panel for one would clear the very selection it reports.
    """

    changed = Signal()
    selection_changed = Signal()
    capped = Signal()  # something was not drawn because MAX_SIGNALS already are
    deleted = Signal(object)  # the user deleted something: the Removal that restore() takes back

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.groups: list[Group] = []
        self.root: list[Entry] = []
        # Ctrl+click plot mode: the selection decides what is drawn and the
        # per-signal checkboxes are left alone, all of them ticked.
        self.plot_mode = False
        self._selected: list[Entry] = []
        self._cap_reported = False  # something was capped since the running batch began
        # How many signals may be drawn: None for no cap, MAX_SIGNALS while a measurement runs.
        self.limit: int | None = None

    def _report_cap(self) -> None:
        self._cap_reported = True
        self.capped.emit()

    @contextmanager
    def batch(self):
        """One ``changed`` (and at most one ``capped``) for a run of edits: each ``changed`` rebuilds the list and
        the graph, so hundreds of signals added one by one would cost that hundreds of times."""
        if self.signalsBlocked():
            yield  # inside another batch, which reports at its end
            return
        self._cap_reported = False
        self.blockSignals(True)
        try:
            yield
        finally:
            self.blockSignals(False)
            self.changed.emit()
            if self._cap_reported:
                self.capped.emit()

    # -- reading -------------------------------------------------------------------

    def entries(self) -> list[Entry]:
        """Every entry in display order: groups first, then the loose signals."""
        ordered: list[Entry] = []
        for group in self.groups:
            ordered.extend(group.entries)
        ordered.extend(self.root)
        return ordered

    def chosen_entries(self) -> list[Entry]:
        """What the user asked to see, in display order: the selection in plot mode, else the ticked signals."""
        if self.plot_mode:
            chosen = set(self._selected)
            return [entry for entry in self.entries() if entry in chosen]
        return [entry for entry in self.entries() if entry.visible]

    def visible_entries(self) -> list[Entry]:
        """What the graph draws: :meth:`chosen_entries`, cut at :attr:`limit` while there is one."""
        return self.chosen_entries()[:self.limit]

    def set_limit(self, limit: int | None) -> None:
        """Cap what is drawn (a running measurement) or lift the cap. No signal is unticked by it."""
        if limit == self.limit:
            return
        over = limit is not None and len(self.chosen_entries()) > limit
        self.limit = limit
        self.changed.emit()
        if over:
            self._report_cap()

    def lanes(self) -> list[Lane]:
        """The graph's lanes in display order, from :meth:`visible_entries` (plot mode included).

        A signal of a separate-lanes group or of the root list has a lane of its own; the visible signals
        of a one-lane group share one (none when none of them is visible).
        """
        shown = set(self.visible_entries())
        lanes: list[Lane] = []
        for group in self.groups:
            members = tuple(entry for entry in group.entries if entry in shown)
            if group.layout == LAYOUT_ONE_LANE:
                if members:
                    lanes.append(Lane(group, members))
            else:
                lanes.extend(Lane(entry, (entry,)) for entry in members)
        lanes.extend(Lane(entry, (entry,)) for entry in self.root if entry in shown)
        return lanes

    def refs_to_decode(self) -> list[SignalRef]:
        """The signals whose samples the page needs: every row of the list, drawn or not, so the panel shows
        Value, Min and Max for the whole list (in Ctrl+click plot mode and past the cap of drawn signals too)."""
        return [entry.ref for entry in self.entries()]

    def live_refs_to_decode(self) -> list[SignalRef]:
        """What a running measurement decodes on every tick, on the GUI thread: the whole list while it fits the
        cap, the drawn ones of a longer list, so a list of hundreds does not cost hundreds of decodes a tick."""
        entries = self.entries()
        if len(entries) > MAX_SIGNALS:
            entries = self.visible_entries()
        return [entry.ref for entry in entries]

    def selection(self) -> list[Entry]:
        return [entry for entry in self.entries() if entry in set(self._selected)]

    def refs(self) -> list[SignalRef]:
        return [entry.ref for entry in self.entries()]

    def entry_for(self, ref: SignalRef) -> Entry | None:
        return next((entry for entry in self.entries() if entry.ref == ref), None)

    def group_of(self, entry: Entry) -> Group | None:
        return next((group for group in self.groups if entry in group.entries), None)

    def group_named(self, name: str) -> Group | None:
        return next((group for group in self.groups if group.name == name), None)

    def __len__(self) -> int:
        return len(self.entries())

    def room(self) -> int:
        """How many more signals can be ticked."""
        if self.limit is None:
            return sys.maxsize
        return max(self.limit - sum(entry.visible for entry in self.entries()), 0)

    def is_full(self) -> bool:
        """Whether :attr:`limit` signals are ticked: another is listed unticked."""
        return not self.room()

    # -- editing -------------------------------------------------------------------

    def _free_color(self) -> int:
        used = {entry.color_index for entry in self.entries()}
        for index in range(MAX_COLORS):
            if index not in used:
                return index
        return len(self.entries()) % MAX_COLORS

    def add(self, ref: SignalRef, group: Group | None = None, *, visible: bool = True,
            color_index: int | None = None, y_range: YRange = YRange()) -> Entry | None:
        """Add ``ref`` to ``group`` (or the root); unticked past the cap. ``None`` when it is already there."""
        if self.entry_for(ref) is not None:
            return None
        # In plot mode the selection decides what is drawn: nothing to cap or to report here.
        ticked = visible and (self.plot_mode or not self.is_full())
        entry = Entry(ref, self._free_color() if color_index is None else color_index, ticked, y_range)
        target = group.entries if group is not None else self.root
        target.append(entry)
        self.changed.emit()
        if visible and not ticked:
            self._report_cap()
        return entry

    def add_message(self, name: str, refs) -> tuple[Group | None, list[Entry]]:
        """Add ``refs`` (the signals of one message) to the group named ``name``, created at the end when
        there is none; signals already listed anywhere stay where they are, and those past
        :attr:`limit` are listed unticked. One ``changed`` signal.

        Returns the group and the entries added; nothing new means no group is created (the existing
        group of that name, or ``None``, comes back with an empty list) and no ``changed``.
        """
        fresh = [ref for ref in dict.fromkeys(refs) if self.entry_for(ref) is None]
        group = self.group_named(name)
        if not fresh:
            return group, []
        if group is None:
            group = Group(name)
            self.groups.append(group)
        room = len(fresh) if self.plot_mode else self.room()
        added = []
        for index, ref in enumerate(fresh):
            entry = Entry(ref, self._free_color(), index < room)
            group.entries.append(entry)
            added.append(entry)
        self.changed.emit()
        if len(fresh) > room:
            self._report_cap()
        return group, added

    def remove(self, entries) -> None:
        wanted = set(entries)
        if not wanted:
            return
        for group in self.groups:
            group.entries = [entry for entry in group.entries if entry not in wanted]
        self.root = [entry for entry in self.root if entry not in wanted]
        self._selected = [entry for entry in self._selected if entry not in wanted]
        self.changed.emit()

    def clear(self) -> None:
        if not self.groups and not self.root:
            return
        self.groups = []
        self.root = []
        self._selected = []
        self.changed.emit()

    def delete(self, entries=(), groups=()) -> Removal | None:
        """The user's delete of signals and groups, as one change that :meth:`restore` can take back.

        A group goes with all its signals. :meth:`remove` and :meth:`clear` are not undoable: the app uses them
        when it replaces a list.
        """
        doomed = set(groups)
        gone = tuple((index, group) for index, group in enumerate(self.groups) if group in doomed)
        wanted = set(entries)
        owners = [(group, group.entries) for group in self.groups if group not in doomed]
        singles = tuple((owner, index, entry) for owner, members in (*owners, (None, self.root))
                        for index, entry in enumerate(members) if entry in wanted)
        if not gone and not singles:
            return None
        removed = {entry for _owner, _index, entry in singles}
        removed.update(entry for _index, group in gone for entry in group.entries)
        removal = Removal(gone, singles, tuple(entry for entry in self._selected if entry in removed))
        for owner, members in owners:
            owner.entries = [entry for entry in members if entry not in removed]
        self.root = [entry for entry in self.root if entry not in removed]
        self.groups = [group for group in self.groups if group not in doomed]
        self._selected = [entry for entry in self._selected if entry not in removed]
        self.changed.emit()
        self.deleted.emit(removal)
        return removal

    def restore(self, removal: Removal) -> bool:
        """Put a :class:`Removal` back where it was; ``False`` when nothing of it could come back.

        A signal listed again since then stays where it is now. The cap on drawn signals still holds.
        """
        listed = {entry.ref for entry in self.entries()}
        room = self.room()
        back: list[Entry] = []
        with self.batch():
            for position, group in removal.groups:
                members = [entry for entry in group.entries if entry.ref not in listed]
                if group.entries and not members:
                    continue  # every signal of it is listed elsewhere now: no empty shell
                group.entries = members
                group.name = self.unique_group_name(group.name)
                self.groups.insert(position, group)
                back.extend(members)
            restored_groups = any(group in self.groups for _position, group in removal.groups)
            for owner, position, entry in removal.entries:
                if entry.ref not in listed:
                    target = owner.entries if owner in self.groups else self.root
                    target.insert(position, entry)
                    back.append(entry)
            returned = set(back)
            for entry in self.entries():
                if entry not in returned:
                    continue
                if self.plot_mode:
                    entry.visible = True  # the selection decides
                elif entry.visible:
                    if room:
                        room -= 1
                    else:
                        entry.visible = False
                        self._report_cap()
            self._selected += [entry for entry in removal.selected if entry in returned]
        return bool(back) or restored_groups

    def set_visible(self, entry: Entry, visible: bool) -> None:
        if self.plot_mode:
            return  # the selection decides; every checkbox stays ticked
        if entry.visible == visible:
            return
        if visible and self.is_full():
            self._report_cap()
            return
        entry.visible = visible
        self.changed.emit()

    def set_group_visible(self, group: Group, visible: bool) -> None:
        if self.plot_mode:
            return
        if visible and self.is_full() and any(entry.visible for entry in group.entries):
            # A partly ticked box only ever asks for "all": with no room left, the click unticks the group.
            visible = False
        self.set_entries_visible(group.entries, visible)

    def set_entries_visible(self, entries, visible: bool) -> None:
        """Tick or untick ``entries`` as one change; ticking stops at the cap. No effect in plot mode."""
        if self.plot_mode:
            return
        wanted = [entry for entry in entries if entry.visible != visible]
        room = self.room() if visible else len(wanted)
        for entry in wanted[:room]:
            entry.visible = visible
        if wanted[:room]:
            self.changed.emit()
        if len(wanted) > room:
            self._report_cap()

    def set_layout(self, group: Group, layout: str) -> None:
        """Draw the group's visible signals in lanes of their own or all in one lane."""
        if layout not in LAYOUTS:
            raise ValueError(f"Unknown group layout {layout!r}")
        if group.layout != layout:
            group.layout = layout
            self.changed.emit()

    def set_y_range(self, owner: Entry | Group, y_range: YRange) -> None:
        """Store how the lane of ``owner`` scales its Y axis."""
        if owner.y_range != y_range:
            owner.y_range = y_range
            self.changed.emit()

    def default_all_y(self) -> None:
        """Default All Y: every entry and group back to auto; stored ranges are kept."""
        changed = False
        for owner in (*self.entries(), *self.groups):
            if owner.y_range.mode != "auto":
                owner.y_range = YRange("auto", owner.y_range.low, owner.y_range.high)
                changed = True
        if changed:
            self.changed.emit()

    def set_expanded(self, group: Group, expanded: bool) -> None:
        if group.expanded != expanded:
            group.expanded = expanded
            self.changed.emit()

    def set_plot_mode(self, enabled: bool, selection=()) -> None:
        """Turn Ctrl+click plot mode on or off.

        Entering it ticks every signal, because the checkboxes stop deciding
        anything: from then on the selection is what the graph draws. Leaving
        it hands the decision back to the checkboxes, all of them on (the first :attr:`limit` while there is one).
        """
        self._selected = [entry for entry in self.entries() if entry in set(selection)]
        if enabled or self.plot_mode:
            for index, entry in enumerate(self.entries()):
                entry.visible = enabled or self.limit is None or index < self.limit
        self.plot_mode = enabled
        self.changed.emit()
        if enabled and self.limit is not None and len(self._selected) > self.limit:
            self._report_cap()

    def set_selection(self, entries) -> None:
        """What the panel has selected; it only matters in plot mode."""
        selected = [entry for entry in self.entries() if entry in set(entries)]
        if selected == self._selected:
            return
        self._selected = selected
        if self.plot_mode:
            self.selection_changed.emit()
            if self.limit is not None and len(selected) > self.limit:
                self._report_cap()

    # -- between lists ----------------------------------------------------------------

    def copy_from(self, other: SignalSet) -> None:
        """Replace this list with a copy of ``other``: groups, order, colours, ticks, Y ranges and plot mode."""
        copies: dict[Entry, Entry] = {}

        def copy(entry: Entry) -> Entry:
            copies[entry] = replace(entry)
            return copies[entry]

        with self.batch():
            self.groups = [replace(group, entries=[copy(entry) for entry in group.entries]) for group in other.groups]
            self.root = [copy(entry) for entry in other.root]
            self.plot_mode = other.plot_mode
            self._selected = [copies[entry] for entry in other.selection()]

    def take(self, source: SignalSet, entries=(), groups=(), *, move: bool = False) -> tuple[int, int]:
        """Copy (or move) signals of ``source`` into this list: ``(taken, already listed here)``.

        A signal goes into the group of the same name as its own, created like it when there is none, and keeps its
        ticks, Y range and, when it is free here, colour. A signal listed here already is left alone, and a move
        leaves it in ``source`` too, so nothing is lost.
        """
        chosen_groups = [group for group in source.groups if group in set(groups)]
        wanted = set(entries).union(*(group.entries for group in chosen_groups))
        moving = [entry for entry in source.entries() if entry in wanted]
        listed = {entry.ref for entry in self.entries()}
        taken: list[Entry] = []
        capped = False

        def target_of(group: Group) -> Group:
            found = self.group_named(group.name)
            if found is None:
                found = replace(group, entries=[])
                self.groups.append(found)
            return found

        with self.batch():
            for group in chosen_groups:
                target_of(group)  # an empty group is something too
            for entry in moving:
                if entry.ref in listed:
                    continue
                owner = source.group_of(entry)
                used = {other.color_index for other in self.entries()}
                color = entry.color_index if entry.color_index not in used else self._free_color()
                ticked = entry.visible and (self.plot_mode or not self.is_full())
                capped |= entry.visible and not ticked
                copy = replace(entry, color_index=color, visible=ticked or self.plot_mode)
                (target_of(owner).entries if owner is not None else self.root).append(copy)
                taken.append(entry)
            if capped:
                self._report_cap()
        if move:
            gone = set(taken)
            emptied = [group for group in chosen_groups if all(entry in gone for entry in group.entries)]
            with source.batch():
                source.remove(gone)
                for group in emptied:
                    source.delete_group(group)
        return len(taken), len(moving) - len(taken)

    def unique_group_name(self, base: str) -> str:
        if self.group_named(base) is None:
            return base
        index = 2
        while self.group_named(f"{base} {index}") is not None:
            index += 1
        return f"{base} {index}"

    def new_group(self, name: str) -> Group:
        group = Group(self.unique_group_name(name))
        self.groups.append(group)
        self.changed.emit()
        return group

    def rename_group(self, group: Group, name: str) -> None:
        name = name.strip()
        if not name or name == group.name:
            return
        group.name = self.unique_group_name(name)
        self.changed.emit()

    def delete_group(self, group: Group) -> None:
        """Remove the group and the signals in it."""
        if group in self.groups:
            self.groups.remove(group)
            self.changed.emit()

    def move(self, entries, group: Group | None, position: int | None = None) -> None:
        """Move ``entries`` into ``group`` (or the root), keeping their order."""
        wanted = set(entries)
        moving = [entry for entry in self.entries() if entry in wanted]
        if not moving:
            return
        moved = set(moving)
        for owner in self.groups:
            owner.entries = [entry for entry in owner.entries if entry not in moved]
        self.root = [entry for entry in self.root if entry not in moved]
        target = group.entries if group is not None else self.root
        index = len(target) if position is None else max(0, min(position, len(target)))
        target[index:index] = moving
        self.changed.emit()

    def move_group(self, group: Group, position: int) -> None:
        self.move_groups([group], position)

    def move_groups(self, groups, position: int) -> None:
        """Move ``groups``, in their current order, so they sit where ``position`` was.

        ``position`` is an index into the list as it is before the move: the groups land in
        front of the one that was at that index (at the end when it is past the last).
        """
        moving = [group for group in self.groups if group in set(groups)]
        if not moving:
            return
        position = max(0, min(position, len(self.groups)))
        before = sum(1 for group in self.groups[:position] if group in moving)
        rest = [group for group in self.groups if group not in moving]
        order = rest[:position - before] + moving + rest[position - before:]
        if order != self.groups:
            self.groups = order
            self.changed.emit()

    def shifted_groups(self, groups, where: str) -> list[Group]:
        """The group order after moving ``groups`` ``"up"``, ``"down"``, to the ``"top"`` or ``"bottom"``.

        Several groups move together; a group already at the edge (or against a selected one
        that is) stays. Nothing changes the model: compare with :attr:`groups` to see whether
        the move would do anything.
        """
        wanted = set(groups)
        order = list(self.groups)
        if where == "top":
            return [g for g in order if g in wanted] + [g for g in order if g not in wanted]
        if where == "bottom":
            return [g for g in order if g not in wanted] + [g for g in order if g in wanted]
        if where == "up":
            for index in range(1, len(order)):
                if order[index] in wanted and order[index - 1] not in wanted:
                    order[index - 1], order[index] = order[index], order[index - 1]
        elif where == "down":
            for index in range(len(order) - 2, -1, -1):
                if order[index] in wanted and order[index + 1] not in wanted:
                    order[index + 1], order[index] = order[index], order[index + 1]
        else:
            raise ValueError(where)
        return order

    def shift_groups(self, groups, where: str) -> None:
        order = self.shifted_groups(groups, where)
        if order != self.groups:
            self.groups = order
            self.changed.emit()
