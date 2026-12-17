"""A :class:`LogView` that grows while a capture runs (Qt-free).

:meth:`LiveView.extend` takes the capture's newest snapshot, which only ever adds frames at the end, and
does work for the new frames alone: pair codes, message names, the filter, message statistics, the latest
frame of every message and the bits sent on every channel. Nothing is proportional to the whole capture except
a filter change (:meth:`LiveView.apply`) and the rare appearance of a new message, which renumbers the codes once.

Rows are in arrival order, which is time order except for the few late frames a capture counts and keeps; for
those ``row_times`` is not monotonic, so :meth:`position_at_time` can be off by a late frame. Statistics and the
latest frame of each message are kept in time order regardless.

Arrays handed out (``rows``, ``pair_codes``, ``pair_values``...) are never written again, so a worker holding an
earlier set keeps a consistent one. :meth:`fixed_index` is the base class's whole-capture build; a window that
follows a capture in fixed position reads :meth:`latest_rows` instead.
"""

from __future__ import annotations

import numpy as np

from can_toolbox.canlog.busstats import slice_bits
from can_toolbox.canlog.decode import keys_of
from can_toolbox.canlog.table import FLAG_BRS, FLAG_ERROR, FLAG_FD, FLAG_REMOTE, FrameTable
from can_toolbox.canlog.view import FrameFilter, LogView, MessageStats, _pair_keys, _split_pair


class _Growing:
    """An append-only numpy array with amortised appends; :attr:`view` is the used part."""

    def __init__(self, dtype, capacity: int = 1024) -> None:
        self._data = np.empty(capacity, dtype)
        self._n = 0

    @property
    def view(self) -> np.ndarray:
        return self._data[: self._n]

    def append(self, values: np.ndarray) -> None:
        end = self._n + len(values)
        if end > len(self._data):
            grown = np.empty(max(end, 2 * len(self._data)), self._data.dtype)
            grown[: self._n] = self._data[: self._n]
            self._data = grown
        self._data[self._n: end] = values
        self._n = end

    def astype(self, dtype) -> None:
        self._data = self._data.astype(dtype)


class _LiveLog:
    """The ``FrameSet`` a LogView reads: the current snapshot and the capture's notes."""

    def __init__(self, frames: FrameTable) -> None:
        self.frames = frames
        self.warnings: tuple[str, ...] = ()


class LiveView(LogView):
    def __init__(self, database=None, start_time: float = 0.0) -> None:
        self._live = _LiveLog(FrameTable.empty(start_time))
        super().__init__(self._live, database)
        self._count = 0
        self._index = np.arange(1024, dtype=np.int64)
        self._pairs_buffer = _Growing(np.int64)
        self._codes_buffer = _Growing(np.uint16)
        self._rows_buffer = _Growing(np.int64)
        self._times_buffer = _Growing(np.int64)
        self._plain = True  # no filter: rows is order
        # pair -> [count, first_ns, last_ns, gap_min_ns, gap_max_ns, gap_sum_ns, last_row]
        self._stats: dict[int, list[int]] = {}
        self._latest: dict[int, int] = {}
        self._latest_time: dict[int, int] = {}
        self.channel_bits: dict[int, tuple[int, int]] = {}
        # channel -> bits of its newest frame (a tie goes to the later arrival): the average load leaves it out
        self.channel_last_bits: dict[int, tuple[int, int]] = {}
        # channel -> [frames, errors, remote, fd, brs, first_ns, last_ns], counted as the frames arrive
        self.channel_counts: dict[int, list[int]] = {}

    # -- growing

    def extend(self, frames: FrameTable) -> np.ndarray:
        """Take the capture's newest snapshot (the old one plus frames at the end). Returns the new frame-table
        rows that pass the filter, in order."""
        old, count = self._count, len(frames)
        if count < old:
            raise ValueError("A live view only grows: the snapshot has fewer frames than before.")
        self._live.frames = self.frames = frames
        if count == old:
            return np.zeros(0, np.int64)
        if count > len(self._index):
            size = len(self._index)
            while size < count:
                size *= 2
            self._index = np.arange(size, dtype=np.int64)
        self._count = count
        self.order = self._index[:count]
        self.order_times = frames.time_ns
        new_pairs = _pair_keys(frames.channel[old:count], frames.arbitration_id[old:count], frames.flags[old:count])
        self._pairs_buffer.append(new_pairs)
        self._pairs = self._pairs_buffer.view
        self._add_codes(new_pairs)
        self._add_bits(old, count)
        new_rows = self.order[old:count]
        if self._plain:
            kept = new_rows
            self.rows = self.order
            self.row_times = frames.time_ns
        else:
            kept = new_rows[self.filter.mask(frames, new_rows, self._names, None, self._signal_names)]
            self._rows_buffer.append(kept)
            self._times_buffer.append(frames.time_ns[kept])
            self.rows = self._rows_buffer.view
            self.row_times = self._times_buffer.view
        self._add_statistics(kept)
        self._add_latest(kept)
        return kept

    def _add_codes(self, new_pairs: np.ndarray) -> None:
        unseen = np.setdiff1d(np.unique(new_pairs), self.pair_values)
        if len(unseen):
            merged = np.union1d(self.pair_values, unseen)
            if len(merged) > 0xFFFF and self._codes_buffer.view.dtype == np.uint16:
                self._codes_buffer.astype(np.uint32)
            if len(self._codes_buffer.view):
                # A new array: the codes handed out earlier belong to the old ``pair_values`` and stay valid.
                remap = np.searchsorted(merged, self.pair_values).astype(self._codes_buffer.view.dtype)
                renumbered = _Growing(self._codes_buffer.view.dtype, len(self._codes_buffer.view))
                renumbered.append(remap[self._codes_buffer.view])
                self._codes_buffer = renumbered
            self.pair_values = merged
            database = self.database
            for pair in unseen.tolist():
                channel, key = _split_pair(pair)
                name = database.message_name(key, channel) if database else ""
                if name:
                    self._names[(channel, key)] = name
                    self._signal_names[(channel, key)] = database.signal_names(key, channel)
        codes = np.searchsorted(self.pair_values, new_pairs).astype(self._codes_buffer.view.dtype)
        self._codes_buffer.append(codes)
        self.pair_codes = self._codes_buffer.view

    def _add_bits(self, start: int, end: int) -> None:
        frames = self.frames
        nominal, fast = slice_bits(frames, start, end)
        channels = frames.channel[start:end]
        for channel in np.unique(channels).tolist():
            here = channels == channel
            before = self.channel_bits.get(channel, (0, 0))
            self.channel_bits[channel] = (before[0] + int(nominal[here].sum(dtype=np.int64)),
                                          before[1] + int(fast[here].sum(dtype=np.int64)))
            flags = frames.flags[start:end][here]
            times = frames.time_ns[start:end][here]
            counts = self.channel_counts.setdefault(channel, [0, 0, 0, 0, 0, int(times.min()), int(times.max())])
            newest = len(times) - 1 - int(np.argmax(times[::-1]))
            if int(times[newest]) >= counts[6]:
                self.channel_last_bits[channel] = (int(nominal[here][newest]), int(fast[here][newest]))
            counts[0] += len(flags)
            counts[1] += int(np.count_nonzero(flags & FLAG_ERROR))
            counts[2] += int(np.count_nonzero(flags & FLAG_REMOTE))
            counts[3] += int(np.count_nonzero(flags & FLAG_FD))
            counts[4] += int(np.count_nonzero(flags & FLAG_BRS))
            counts[5] = min(counts[5], int(times.min()))
            counts[6] = max(counts[6], int(times.max()))

    def _add_latest(self, rows: np.ndarray) -> None:
        """The newest kept frame (by time stamp, a tie goes to the later arrival) of every channel and ID, error
        and remote frames included (fixed position)."""
        if not len(rows):
            return
        pairs = self._pairs[rows]
        times = self.frames.time_ns[rows]
        order = np.lexsort((np.arange(len(rows)), times, pairs))
        pairs, times, rows = pairs[order], times[order], rows[order]
        last = np.concatenate((np.flatnonzero(np.diff(pairs)), [len(pairs) - 1]))
        for pair, time, row in zip(pairs[last].tolist(), times[last].tolist(), rows[last].tolist()):
            if time >= self._latest_time.get(pair, time):
                self._latest[pair] = row
                self._latest_time[pair] = time

    def _entry(self, times: np.ndarray, row: int) -> list[int]:
        """``[count, first, last, gap_min, gap_max, gap_sum, last_row]`` of one message from its sorted times."""
        gaps = np.diff(times)
        return [len(times), int(times[0]), int(times[-1]), int(gaps.min()) if len(gaps) else -1,
                int(gaps.max()) if len(gaps) else -1, int(gaps.sum()) if len(gaps) else 0, row]

    def _add_statistics(self, rows: np.ndarray) -> None:
        if not len(rows):
            return
        frames = self.frames
        data = rows[keys_of(frames.arbitration_id[rows], frames.flags[rows]) >= 0]
        if not len(data):
            return
        pairs = self._pairs[data]
        times = frames.time_ns[data]
        order = np.lexsort((times, pairs))
        data, pairs, times = data[order], pairs[order], times[order]
        # One pass over the new frames for all messages; only filling the entries goes message by message.
        starts = np.concatenate(([0], np.flatnonzero(np.diff(pairs)) + 1))
        ends = np.append(starts[1:], len(pairs))
        found = [self._stats.get(pair) for pair in pairs[starts].tolist()]
        new = np.fromiter((entry is None for entry in found), np.bool_, len(found))
        gaps = np.empty(len(times), np.int64)  # to the frame before of the same message
        gaps[1:] = times[1:] - times[:-1]
        gaps[starts] = times[starts] - np.fromiter(
            (0 if entry is None else entry[2] for entry in found), np.int64, len(found))
        first = starts[new]  # a message's first frame ever has no gap: keep it out of the three results
        gaps[first] = np.iinfo(np.int64).max
        lows = np.minimum.reduceat(gaps, starts)
        gaps[first] = -1
        highs = np.maximum.reduceat(gaps, starts)
        gaps[first] = 0
        sums = np.add.reduceat(gaps, starts)
        for entry, start, end, low, high, total in zip(found, starts.tolist(), ends.tolist(), lows.tolist(),
                                                       highs.tolist(), sums.tolist()):
            pair = int(pairs[start])
            count = end - start
            row = int(data[end - 1])  # the group is sorted by time, ties in arrival order
            if entry is None:
                self._stats[pair] = [count, int(times[start]), int(times[end - 1]), low if count > 1 else -1, high,
                                     total, row]
            elif int(times[start]) < entry[2]:
                # A late frame: its gaps cannot be added to the running ones. Rare, so measure the message again.
                self._stats[pair] = self._measure(pair)
            else:
                entry[3] = low if entry[3] < 0 else min(entry[3], low)
                entry[4] = max(entry[4], high)
                entry[0] += count
                entry[2] = int(times[end - 1])
                entry[5] += total
                entry[6] = row

    def _measure(self, pair: int) -> list[int]:
        """The statistics entry of one message from all its kept frames."""
        frames = self.frames
        rows = self.rows[self._pairs[self.rows] == pair]
        rows = rows[keys_of(frames.arbitration_id[rows], frames.flags[rows]) >= 0]
        order = np.argsort(frames.time_ns[rows], kind="stable")
        rows = rows[order]
        return self._entry(frames.time_ns[rows], int(rows[-1]))

    # -- what the base class computes from the whole table

    @property
    def origin_ns(self) -> int:
        return int(self.frames.time_ns[0]) if self._count else 0

    def apply(self, frame_filter: FrameFilter) -> np.ndarray:
        """Filter the whole capture so far (once); frames that arrive later are filtered by :meth:`extend`."""
        if frame_filter.frames is not None:
            raise ValueError("A signal condition applies to a finished log, not to a running capture.")
        self.filter = frame_filter
        self._plain = frame_filter == FrameFilter()
        self._stats.clear()
        self._latest.clear()
        self._latest_time.clear()
        if self._plain:
            self.rows = self.order
            self.row_times = self.frames.time_ns
            kept = self.order
        else:
            kept = self.order[frame_filter.mask(self.frames, self.order, self._names, None, self._signal_names)]
            self._rows_buffer = _Growing(np.int64, max(len(kept), 1024))
            self._rows_buffer.append(kept)
            self._times_buffer = _Growing(np.int64, max(len(kept), 1024))
            self._times_buffer.append(self.frames.time_ns[kept])
            self.rows = self._rows_buffer.view
            self.row_times = self._times_buffer.view
        self._add_statistics(kept)
        self._add_latest(kept)
        return self.rows

    def latest_rows(self) -> tuple[np.ndarray, np.ndarray]:
        """``(pairs, rows)``: the newest frame of every channel and ID that passes the filter, pairs ascending."""
        pairs = np.fromiter(sorted(self._latest), np.int64, len(self._latest))
        rows = np.fromiter((self._latest[int(pair)] for pair in pairs), np.int64, len(pairs))
        return pairs, rows

    @property
    def message_count(self) -> int:
        """How many channel/ID messages have been seen (the catalog grows when it does)."""
        return len(self._stats)

    def statistics(self) -> list[MessageStats]:
        origin = self.origin_ns
        result = []
        for pair in sorted(self._stats):
            count, first, last, low, high, total, _ = self._stats[pair]
            channel, key = _split_pair(pair)
            result.append(MessageStats(
                channel=channel, key=key, name=self._names.get((channel, key), ""), count=count,
                first_s=(first - origin) / 1e9, last_s=(last - origin) / 1e9,
                cycle_min_ms=low / 1e6 if count > 1 else None,
                cycle_avg_ms=total / (count - 1) / 1e6 if count > 1 else None,
                cycle_max_ms=high / 1e6 if count > 1 else None))
        return result
