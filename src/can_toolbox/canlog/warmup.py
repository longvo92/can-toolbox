"""Compile the Numba kernels ahead of the first log (Qt-free).

A frozen executable has no on-disk Numba cache, so the first BLF read and the
first decoded signal would each pay the compilation. Running the kernels once
on tiny synthetic input, with the argument types real logs use, moves that cost
off the first open. Numba serializes compilation, so a log opened while this
runs only waits for what is left.
"""

from __future__ import annotations

import struct


def warm_up() -> None:
    import numpy as np

    from can_toolbox.canlog import blf, decode, measurement, view

    # One CAN message object (header version 1, nanosecond timestamps) on channel 1.
    body = struct.pack("<HBBL8s", 1, 0, 8, 0x123, bytes(range(8)))
    header = struct.pack("<LHHQ", 2, 0, 0, 1000)
    size = 16 + len(header) + len(body)
    data = struct.pack("<4sHHLL", b"LOBJ", 16 + len(header), 1, size, 1) + header + body
    buffer = np.frombuffer(data, np.uint8)
    skipped = np.zeros(blf._TYPE_SLOTS, np.int64)
    table, _ = blf._scan_buffer(buffer, 0.0, skipped, "warm-up")
    matrix = table.payload_matrix(np.arange(len(table)), 8)
    decode._extract_raw(matrix, 0, 8, False)
    decode._extract_raw(matrix, 7, 8, True)
    codes, values = view.dense_pair_codes(view.pair_keys(table))
    rows = np.arange(len(table), dtype=np.int64)
    view.FixedIndex.from_codes(table.time_ns, rows, codes, values)
    # Logs with more than 65 535 distinct (channel, ID) pairs carry 32-bit codes.
    view.group_by_code(codes.astype(np.uint32), rows, table.time_ns, len(values))
    # Merging sources: two interleaved runs.
    measurement.merge_order(np.asarray([0, 2, 1, 3], np.int64), np.asarray([0, 2, 4], np.int64))
    # Many sources use the pairwise merge.
    measurement.merge_order(np.asarray([1, 0] * 5, np.int64), np.arange(0, 11, dtype=np.int64))
