"""Geberit application-layer frames (Geberit.ComLib.Core.Frame).

Frame layouts (inside the inner COBS+CRC layer):
  RawFrame:     cmd | payload
  AddressFrame: cmd | dpid u16LE (|0x8000 if instance present) | [instance] | payload
  StatusFrame:  cmd | address | status u8
"""

import enum


class UFrame:

    def __init__(self, frameType: int):
        self.frameType = frameType

    def toBytes(self) -> bytearray:
        x = bytearray()
        x.append(((self.frameType << 3) & 224) | ((self.frameType << 2) & 12) | 3)
        return x

    def isReset(self):
        return self.frameType == 7

    @classmethod
    def fromBytes(cls, data: bytearray):
        return cls(int((data[0] & 224) >> 3 | (data[0] & 12) >> 2))


class SFrame:

    SFRAME_TYPE_RR = 0
    SFRAME_TYPE_RNR = 1
    SFRAME_TYPE_REJ = 2
    SFRAME_TYPE_SREJ = 3

    def __init__(self, nr, frameType, receiveNotReady: bool = False):
        self.nr = nr
        self.frameType = frameType
        self.receiveNotReady = receiveNotReady

    def toBytes(self) -> bytearray:
        x = bytearray()
        readyness = 1 if self.receiveNotReady else 0
        x.append(((self.nr << 5) & 0xE0) | ((readyness << 2) & 0xC) | 1)
        return x

    @classmethod
    def fromBytes(cls, data: bytearray):
        b2 = (data[0] >> 5 & 7)
        frameType = (data[0] >> 2 & 3)
        receiveNotReady = None
        if (data[0] & 12) == 0:
            receiveNotReady = False
        elif (data[0] & 12) == 4:
            receiveNotReady = True

        return cls(b2, frameType, receiveNotReady)


class IFrame:

    def __init__(self, nr: int, ns: int, data: bytearray):
        self.nr = nr
        self.ns = ns
        self.data = data

    def toBytes(self) -> bytearray:
        x = bytearray()
        x.append(((self.nr << 5) & 0xE0) | ((self.ns << 1) & 0xE))
        x.extend(self.data)
        return x

    @classmethod
    def fromBytes(cls, data: bytearray):
        b = (data[0] >> 1 & 7)
        b2 = (data[0] >> 5 & 7)
        payload = data[1:]

        return cls(b2, b, payload)


class CommandId(enum.IntEnum):
    Inventory = 0x00
    InventoryCount = 0x01
    InventoryData = 0x02
    DatapointInfo = 0x05
    DatapointInfoData = 0x06
    DatapointInfoError = 0x07
    ReadCmd = 0x10
    ReadAns = 0x11
    ReadError = 0x12
    ReadDefault = 0x13
    ReadDefaultData = 0x14
    ReadDefaultError = 0x15
    WriteCmd = 0x20
    WriteAck = 0x21
    WriteError = 0x22
    ResetDatapoint = 0x23
    ResetDatapointAck = 0x24
    ResetDatapointError = 0x25
    NotifyEnable = 0x30
    NotifyDisable = 0x31
    NotifyAck = 0x32
    NotifyError = 0x33
    NotifyData = 0x34
    Unlock = 0x40
    UnlockAck = 0x41
    UnlockError = 0x42
    EventStorageInventory = 0x50
    EventStorageInventoryCount = 0x51
    EventStorageInventoryData = 0x52
    ReadEventStorageWithIndexCmd = 0x55
    ReadEventStorageCount = 0x56
    ReadEventStorageData = 0x57
    ReadEventStorageError = 0x58
    ReadEventStorageWithTimeWindowCmd = 0x59
    ReadEventStorageCauses = 0x60
    ReadEventStorageCausesCount = 0x61
    ReadEventStorageCausesData = 0x62
    ReadEventStorageCausesError = 0x63
    ListInventoryCmd = 0x70
    ListInventoryCount = 0x71
    ListInventoryData = 0x72
    ReadListCmd = 0x73
    ReadListAck = 0x74
    ReadListData = 0x75
    ListNotify = 0x76
    ListNotifyAck = 0x77
    ListNotifyData = 0x78
    TunnelFrame = 0xD0
    DeviceStatusData = 0xE0
    LinkTestWrite = 0xF0
    LinkTestNotify = 0xF1
    LoopbackRequest = 0xF2
    LoopbackResponse = 0xF3
    CapabilitiesCmd = 0xFD
    CapabilitiesAck = 0xFE


# CommandIds that carry a DataPointAddress (AddressFrame), per FrameHandler.m_k
ADDRESS_COMMANDS = {
    CommandId.InventoryData,
    CommandId.DatapointInfoData,
    CommandId.ReadCmd,
    CommandId.ReadAns,
    CommandId.ReadDefault,
    CommandId.ReadDefaultData,
    CommandId.WriteCmd,
    CommandId.WriteAck,
    CommandId.ResetDatapoint,
    CommandId.ResetDatapointAck,
    CommandId.NotifyEnable,
    CommandId.NotifyDisable,
    CommandId.NotifyAck,
    CommandId.NotifyData,
}

# CommandIds parsed as StatusFrame (address + 1 status byte)
STATUS_COMMANDS = {
    CommandId.DatapointInfoError,
    CommandId.ReadError,
    CommandId.ReadDefaultError,
    CommandId.WriteError,
    CommandId.ResetDatapointError,
    CommandId.NotifyError,
}


def encode_address(dpid: int, instance: int = None) -> bytes:
    addr = (dpid | 0x8000) if instance is not None else dpid
    raw = addr.to_bytes(2, "little")
    if instance is not None:
        raw += bytes([instance])
    return raw


def decode_address(data: bytes):
    """-> (dpid, instance, payload_offset). Instance flag = bit15 of the
    little-endian dpid word."""
    raw = int.from_bytes(data[1:3], "little")
    if raw & 0x8000:
        return raw & 0x7FFF, data[3], 4
    return raw, None, 3


def encode_frame(cmd: int, payload: bytes = b"", dpid: int = None, instance: int = None) -> bytes:
    out = bytes([cmd])
    if dpid is not None:
        out += encode_address(dpid, instance)
    return out + payload


def decode_frame(data: bytes) -> dict:
    cmd = CommandId(data[0])
    frame = {"id": cmd, "dpid": None, "instance": None, "payload": b"", "status": None}
    if cmd in ADDRESS_COMMANDS or cmd in STATUS_COMMANDS:
        frame["dpid"], frame["instance"], off = decode_address(data)
        frame["payload"] = data[off:]
    else:
        frame["payload"] = data[1:]
    if cmd in STATUS_COMMANDS:
        frame["status"] = frame["payload"][-1] if frame["payload"] else None
        frame["payload"] = frame["payload"][:-1]
    return frame
