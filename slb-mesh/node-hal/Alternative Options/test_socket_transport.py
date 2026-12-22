"""Socket 长度帧与三节点并发自检。"""

from __future__ import annotations

import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import config
from common.gb46750_protocol import (
    decode_packet, encode_packet, frame_service_indication,
    unframe_service_indication,
)
from Gnode_rk3566.main import create_drone
from socket_transport import SocketFrameSender, SocketFrameServer


class SocketTransportTests(unittest.TestCase):
    def test_three_t_nodes_reach_one_g_node(self):
        server = SocketFrameServer("127.0.0.1", 0)
        senders = [SocketFrameSender("127.0.0.1", server.port, 0.05)
                   for _ in range(3)]
        try:
            expected = set()
            for index, sender in enumerate(senders):
                drone = create_drone(index)
                drone.phase = drone.PHASE_CRUISE
                drone.update(1.0)
                state = drone.get_state()
                expected.add(state.product_id)
                packet = encode_packet(
                    drone.get_data_items(state), config.PROTOCOL_VERSION)
                sender.send(frame_service_indication(
                    packet,
                    msg_type=config.SLB_SERVICE_INDICATION_MSG_TYPE,
                    service_uuid=config.SLB_SERVICE_UUID))

            deadline = time.monotonic() + 4.0
            frames = []
            while time.monotonic() < deadline and len(frames) < 3:
                frames.extend(server.drain())
                time.sleep(0.02)
            self.assertEqual(len(frames), 3)
            actual = set()
            for frame in frames:
                msg_type, uuid, payload = unframe_service_indication(frame)
                self.assertEqual(msg_type, 0x03)
                self.assertEqual(uuid, 0x061A)
                actual.add(decode_packet(payload)["items"]["001"])
            self.assertEqual(actual, expected)
        finally:
            for sender in senders:
                sender.close()
            server.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
