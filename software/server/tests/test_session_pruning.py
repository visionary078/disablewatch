import asyncio
import unittest
from unittest.mock import patch

import server


class SessionPruningTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_turn_generation_survives_pruning(self):
        lock = asyncio.Lock()
        await lock.acquire()
        clocks = {"active": 7, "idle": 2}
        with patch.object(server, "TURN_CLOCK", clocks), \
             patch.object(server, "LIVE_LAST", {}), \
             patch.object(server, "VISUAL_TURNS", {}), \
             patch.object(server, "INFER_LOCKS", {"active": lock}), \
             patch.object(server, "SECOND_LOCKS", {}), \
             patch.object(server, "ASR_LOCKS", {}):
            server._prune_session_maps(max_keys=1)
            self.assertEqual(clocks, {"active": 7})
            self.assertEqual(server._next_turn("active"), 8)
        lock.release()
