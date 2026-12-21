import json
from pathlib import Path

from fusion_ra.device import FusionUnit
from fusion_ra.protocol import fusion as fp
from fusion_ra.protocol.n2k import CanId, FastPacketAssembler, N2kMessage, split_fast_packet

FIX = Path(__file__).parent / "fixtures"


def test_canid_roundtrip_pdu1_and_pdu2():
    cmd = CanId(3, 126720, 0, 10)
    assert cmd.encode() == 0x0DEF0A00
    assert CanId.decode(0x0DEF0AB3) == CanId(3, 126720, 0xB3, 10)
    st = CanId.decode(CanId(7, 130820, 10).encode())
    assert (st.pgn, st.source, st.destination) == (130820, 10, 255)


def test_fast_packet_roundtrip():
    payload = bytes(range(20))
    asm = FastPacketAssembler({130820})
    can_id = CanId(7, 130820, 10).encode()
    out = [asm.feed(can_id, f) for f in split_fast_packet(payload, seq=3)]
    assert out[-1].payload == payload and all(o is None for o in out[:-1])


def test_command_encodings_match_signalk_plugin():
    assert fp.request_status() == bytes.fromhex("a3990100")
    assert fp.set_zone_volume(0, 12) == bytes.fromhex("a39918 00 00 0c".replace(" ", ""))
    assert fp.set_power(True) == bytes.fromhex("a3991c0001")
    assert fp.set_mute(True) == bytes.fromhex("a399110001")
    assert fp.set_source(8) == bytes.fromhex("a399020008")
    assert fp.media(8, fp.MediaCmd.PLAY) == bytes.fromhex("a39903000801")


class _NullTransport:
    async def send(self, *a, **k):
        pass


def test_status_dump_from_ra770():
    unit = FusionUnit(_NullTransport(), address=10)
    for m in json.loads((FIX / "bus_scan_on.json").read_text()):
        unit.handle_message(N2kMessage(m["pgn"], m["src"], m["dst"], 7, bytes.fromhex(m["hex"])))
    s = unit.state
    assert s.name == "Fusion Stereo"
    assert s.power is True
    assert s.ip == "192.0.2.51"
    assert [z.volume for z in s.zones] == [4, 1, 1, 9]
    assert s.zones[0].name == "Saloon"
    assert s.current_source_id == 8 and s.sources[8].name == "BT"
    assert s.sources[8].type == fp.SourceType.BLUETOOTH
    assert (s.track.title, s.track.artist, s.track.album) == ("Hide Away", "Empty Trail", "Bare")
    assert s.track.length_ms == 289805


def test_encoders_match_fusion_nrx_remote():
    """Commands captured from a Fusion NRX remote (N2K addr 34, assigned to zone 4)."""
    sent = {bytes.fromhex(r["hex"]) for r in json.loads((FIX / "nrx_commands.json").read_text())}
    ours = {fp.set_zone_volume(3, 9), fp.media(8, fp.MediaCmd.PAUSE), fp.media(8, fp.MediaCmd.NEXT),
            fp.media(8, fp.MediaCmd.PREV), fp.set_source(8), fp.set_source(3), fp.set_mute(True),
            fp.set_mute(False), fp.request_status()}
    assert ours <= sent


def test_truncated_status_is_ignored_not_fatal():
    unit = FusionUnit(_NullTransport(), address=10)
    # power status with its value byte cut off, and a garbage volume message
    for payload in (bytes.fromhex("a3992080"), bytes.fromhex("a3991d80")):
        assert unit.handle_message(N2kMessage(130820, 10, 255, 7, payload))
    assert unit.state.power is None


def test_fast_packet_lost_frame_drops_message_then_recovers():
    asm = FastPacketAssembler({130820})
    can_id = CanId(7, 130820, 10).encode()
    frames = split_fast_packet(bytes(range(20)), seq=1)
    assert asm.feed(can_id, frames[0]) is None
    assert asm.feed(can_id, frames[2]) is None  # frame 1 lost -> message dropped
    good = split_fast_packet(bytes(range(9)), seq=2)
    out = [asm.feed(can_id, f) for f in good]
    assert out[-1].payload == bytes(range(9))


def test_fast_packet_rejects_oversized_length():
    asm = FastPacketAssembler({130820})
    can_id = CanId(7, 130820, 10).encode()
    assert asm.feed(can_id, bytes([0x20, 250, 0, 0, 0, 0, 0, 0])) is None


def test_zones_from_settings_and_capabilities():
    unit = FusionUnit(_NullTransport(), address=10)
    assert [z.index for z in unit.zones] == [0]  # nothing known yet: no phantom zones
    unit.state.settings.update({3: 1, 4: 1, 5: 0})
    assert [z.index for z in unit.zones] == [0, 1, 2]
    unit.state.zone_capabilities = [0x3F, 0, 0x3F, 0]  # model has no zone 2
    assert [z.index for z in unit.zones] == [0, 2]


def test_ra770_dump_reports_four_zones():
    unit = FusionUnit(_NullTransport(), address=10)
    for m in json.loads((FIX / "bus_scan_on.json").read_text()):
        unit.handle_message(N2kMessage(m["pgn"], m["src"], m["dst"], 7, bytes.fromhex(m["hex"])))
    assert [z.index for z in unit.zones] == [0, 1, 2, 3]
