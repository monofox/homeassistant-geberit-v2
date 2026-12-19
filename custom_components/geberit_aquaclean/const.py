"""Constants for the Geberit AquaClean integration."""

DOMAIN = "geberit_aquaclean"

CONF_ADDRESS = "address"

# GATT characteristics (Geberit ComLib Bluetooth node)
WRITE_UUID = "559eb001-2390-11e8-b467-0ed5f89f718b"
NOTIFY_UUID = "559eb002-2390-11e8-b467-0ed5f89f718b"

GATT_CHUNK = 20   # outer COBS chunk = ATT write length
SEC_CHUNK = 63    # inner COBS chunk = one 0x20 I-frame payload

# datapoint IDs used for derived entities
DP_USER_DETECTION_STATUS = 607  # enum: 0 absent / 1 present

# control entities: key -> (set/command DP, status DP, display name)
# SET_ACTIVE_* / START_STOP_* write DPs paired with their *_STATUS read DP
SELECT_CONTROLS = {
    "anal_spray_intensity":     (570, 571, "Anal spray intensity"),
    "anal_spray_arm_position":  (572, 573, "Anal spray arm position"),
    "shower_water_temperature": (574, 575, "Shower water temperature"),
    "lady_spray_intensity":     (858, 859, "Lady spray intensity"),
    "lady_water_temperature":   (861, 862, "Lady water temperature"),
    "lady_spray_arm_position":  (864, 865, "Lady spray arm position"),
}
SWITCH_CONTROLS = {
    "anal_oscillation": (576, 577, "Anal oscillation"),
    "lady_oscillation": (578, 579, "Lady oscillation"),
}
# key -> (command DP, value byte, display name)
BUTTON_COMMANDS = {
    "anal_shower_start":        (563, 1, "Start anal shower"),
    "anal_shower_stop":         (563, 0, "Stop anal shower"),
    "lady_shower_start":        (868, 1, "Start lady shower"),
    "lady_shower_stop":         (868, 0, "Stop lady shower"),
    "spray_arm_cleaning_start": (566, 1, "Start spray arm cleaning"),
    "spray_arm_cleaning_stop":  (566, 0, "Stop spray arm cleaning"),
    "descaling_start":          (584, 1, "Start descaling"),
    "descaling_stop":           (584, 0, "Stop descaling"),
}
