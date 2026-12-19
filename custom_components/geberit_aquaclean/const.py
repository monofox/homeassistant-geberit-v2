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
