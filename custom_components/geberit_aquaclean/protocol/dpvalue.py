"""DataPoint definitions and value decoding.

InventoryData payload layout (Geberit.ComLib.Core FrameHandler):
  payload[0]    = version
  payload[1]    = DataPointType byte
  payload[2:6]  = Min  (i32LE if type==Signed else u32LE)
  payload[6:10] = Max  (same)
  payload[10]   = bit7 IsInternal | bit0-6 DpBehavior

The InventoryData AddressFrame's instance field carries the number of
instances (1 if absent).

Value encoding by DataPointType:
  Enum/OnOff/OnOffAuto: u8
  String: UTF-8, NUL-terminated
  Signed: i32LE
  all numerics/times: u32LE   (TimestampUtc: unix seconds)
"""

import enum
from dataclasses import dataclass, field
from typing import List, Optional

from .dp_defs import dp_name, dp_text


class DataPointType(enum.IntEnum):
    Unused = 0
    Binary = 1
    MilliSeconds = 2
    Seconds = 3
    Minutes = 4
    Hours = 5
    Permill = 6
    Percent = 7
    String = 8
    Counter = 9
    Enum = 10
    OffOn = 11
    OffOnAuto = 12
    TimeStampUtc = 13
    TimeStampLocal = 14
    Signed = 15


class DpBehavior(enum.IntEnum):
    Info = 0
    Status = 1
    Command = 2
    Nvm = 3
    Protected = 4
    CommandLocked = 5


@dataclass
class DataPointDefinition:
    dpid: int
    version: int
    type: int
    instances: int
    minimum: int
    maximum: int
    is_internal: bool
    behavior: int
    description: str = ""
    value_texts: List[str] = field(default_factory=list)
    instance_names: List[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return dp_name(self.dpid)

    @property
    def type_name(self) -> str:
        try:
            return DataPointType(self.type).name
        except ValueError:
            return f"type{self.type}"

    @property
    def behavior_name(self) -> str:
        try:
            return DpBehavior(self.behavior).name
        except ValueError:
            return f"beh{self.behavior}"

    @property
    def notifiable(self) -> bool:
        # IDataPointDefinition.IsNotifiable => Behavior == DpBehavior.Status
        return self.behavior == DpBehavior.Status

    @property
    def readable(self) -> bool:
        # IDataPointDefinition.IsReadable => everything but Command/CommandLocked
        return self.behavior not in (DpBehavior.Command, DpBehavior.CommandLocked)


def parse_inventory_entry(dpid: int, instance, payload: bytes) -> Optional[DataPointDefinition]:
    """Parse one InventoryData AddressFrame payload (11 bytes)."""
    if len(payload) != 11:
        return None
    version, type_ = payload[0], payload[1]
    signed = type_ == DataPointType.Signed
    fmt = "i" if signed else "I"
    minimum = int.from_bytes(payload[2:6], "little", signed=signed)
    maximum = int.from_bytes(payload[6:10], "little", signed=signed)
    # C# overrides: OffOnAuto 0..2, OffOn 0..1, Percent/Permill default range
    if type_ == DataPointType.OffOnAuto:
        minimum, maximum = 0, 2
    elif type_ == DataPointType.OffOn:
        minimum, maximum = 0, 1
    elif type_ == DataPointType.Percent and minimum == 0 and maximum == 0:
        maximum = 100
    elif type_ == DataPointType.Permill and minimum == 0 and maximum == 0:
        maximum = 1000
    is_internal = bool(payload[10] & 0x80)
    behavior = payload[10] & 0x7F
    desc, vts, its = dp_text(dpid, version) or ("", [], [])
    return DataPointDefinition(
        dpid=dpid,
        version=version,
        type=type_,
        instances=instance if instance is not None else 1,
        minimum=minimum,
        maximum=maximum,
        is_internal=is_internal,
        behavior=behavior,
        description=desc,
        value_texts=list(vts),
        instance_names=list(its),
    )


def decode_value(definition: Optional[DataPointDefinition], payload: bytes):
    """Decode a ReadAns/NotifyData payload according to the DP type."""
    t = definition.type if definition else None
    if t == DataPointType.String:
        return payload.split(b"\x00", 1)[0].decode("utf-8", "replace")
    if t in (DataPointType.Enum, DataPointType.OffOn, DataPointType.OffOnAuto):
        return payload[0] if payload else None
    if t == DataPointType.Signed:
        return int.from_bytes(payload[:4], "little", signed=True)
    if t == DataPointType.Binary or t is None:
        return payload
    # numerics + timestamps: u32LE
    if len(payload) == 4:
        return int.from_bytes(payload, "little")
    return payload


def format_value(definition: Optional[DataPointDefinition], payload: bytes) -> str:
    v = decode_value(definition, payload)
    if definition and isinstance(v, int) and \
            definition.type in (DataPointType.Enum, DataPointType.OffOn,
                                DataPointType.OffOnAuto) and \
            v < len(definition.value_texts):
        return f"{definition.value_texts[v]} ({v})"
    if isinstance(v, bytes):
        return v.hex()
    return str(v)
