# Spoolman integration

Spoolman support is optional. AFC remains the owner of the lane assignment and
this add-on only calls AFC's `set_spoolID(..., gcmd="callback")` after a safe,
unique result. Network requests run through AFC's Moonraker writer queue. No
request runs on Klipper's reactor thread.

## Configuration

Use Spoolman **v0.27.0 or newer**. Version 0.27.0 introduced the native
electronic-tag API used to associate a UID with a spool. Older versions do not
support this native binding and are outside the supported configuration.
Spoolman `rfid_tag` custom extra fields are not required for native tag lookup
or linking.

```ini
[afc_pn532]
spoolman_lookup: True
spoolman_auto_create: False
# Optional legacy extra-field search key. Native tag linking needs no extra field.
spoolman_rfid_key: rfid
```

`spoolman_lookup` controls UID lookup and assignment. When it is `False`, the
reader goes directly to the configured tag parser and does not contact
Spoolman. Parsed fields are then written to the AFC lane using AFC's public
commands. `spoolman_auto_create` has no effect while lookup is disabled. It is
`False` by default because creating a database record is a persistent action.
`spoolman_rfid_key` only searches legacy custom extra fields on existing
records. It can be omitted when all tags are stored through Spoolman's native
electronic-tag API.

When `spoolman_lookup: True`, startup checks Moonraker's `server/config` for a
configured `[spoolman]` section. If the section or its server URL is absent,
lookup is forced off and the console reports that parsed fields will be
applied directly to AFC. The check runs in a background worker so a Moonraker
startup delay does not block Klipper. AFC's own Moonraker connection event can
confirm the result. Automatic fallback is reported to the web console at every
`debug` level. Normal Spoolman startup status appears there at top-level
`debug: 2` through `4`. All startup details remain in `afc_pn532.log`.

## Direct AFC lane updates without Spoolman

When direct mode is active, the add-on does not create a Spoolman record and
does not set `spool_id`. It updates only fields present in the parsed tag.
The mapping is:

| Parsed field | AFC command |
|---|---|
| `color_hex`, `second_color_hex` | `SET_COLOR` |
| `material`, `density`, `diameter_mm`, `spool_weight_g` | `SET_MATERIAL` |
| `weight_g` | `SET_WEIGHT` |
| `brand`, `material_detail` | `SET_FILAMENT_INFO` |
| `extruder_temp` or nozzle range, plus `bed_temp` | `AFC_SET_SPOOL_TEMP` |

The add-on ignores absent or invalid fields and does not invent values. If a
lane already has a Spoolman `spool_id`, the complete direct update is skipped
to avoid overwriting that assignment. Each command and any skipped field are
written to `afc_pn532.log`. A failure in one AFC command is logged and the
remaining commands are still attempted.

## Temperature selection

Direct AFC updates and new Spoolman filament records use the same rule.
An explicit `extruder_temp` takes priority. For a tag with both `min_temp`
and `max_temp`, the add-on follows Happy Hare and rounds the midpoint to
whole degrees. For example, a range of 190 to 230 C gives 210 C. A single
valid bound is used as supplied. A reversed range is ignored. The bed
setting comes from `bed_temp`. Missing values stay unset so AFC can use
its material defaults during tool changes.

The add-on writes `settings_extruder_temp` and `settings_bed_temp` only
when it creates a new filament type. A UID match or reuse of a filament
type preserves its stored temperatures, including blank settings. To set
temperatures for an older spool, edit its filament in Spoolman and refresh
the assignment in AFC. Check `ignore_spoolman_material_temps` in AFC if
the lane still has no nozzle temperature.

With `debug: 1` or higher, a successful deep read logs the available
temperature fields in `afc_pn532.log`. A UID-only lookup has no tag
temperature fields to log.

## UID-first lookup

With lookup enabled, the sequence is:

1. Read and normalize the PN532 UID.
2. Query Spoolman's native `/v1/spool?tag=<UID>` endpoint.
3. Fall back to the complete spool list when the server does not implement the
   native filter or when AFC/Happy Hare legacy extra fields are used.
4. Assign the lane only for exactly one matching spool.
5. Skip rich tag parsing when that unique match exists.
6. On a miss, read the tag memory and parse supported metadata. The UID is
   preserved if the memory read or parser fails.

Native Spoolman tags are compared after removing separators and upper-casing
hex digits. For existing records, the compatibility lookup also checks the
configured legacy extra field plus `rfid_tag` and `rfid`, including JSON arrays
and comma-separated values. New UID links use Spoolman's native tag API.
Duplicate, conflicting, stale, or failed matches never overwrite the current
lane assignment. A delayed reply is discarded if a newer read, tag removal, or
manual spool change occurred first.

## Optional record creation

With `spoolman_auto_create: True`, an unmatched parsed tag with a material may
create a vendor, filament type, and spool. The UID is linked with Spoolman's
native `POST /v1/spool/<id>/tag` API. Existing vendors and filament types are
reused when their material, vendor, and color match. The default density is
1.24 g/cm? and the default diameter is 1.75 mm when the tag does not provide
those values. A positive tag weight is stored on the filament type and used as
the spool's initial and remaining weight. If the tag has no usable weight, the
add-on uses an existing positive filament weight or defaults the new filament
and spool to 1000 g. The 1000 g default treats the newly created spool as full.
The filament name is `<brand> <material>`; color remains in Spoolman's
`color_hex` field and is not appended to the name.

A missing material, invalid Spoolman response, duplicate UID, unavailable
server, or failed tag link stops creation. A failure never changes the AFC
lane's current spool. Creation is not retried automatically and it does not
write anything back to the physical tag.

Embedded positive `spool_id` or `spoolman_id` values are checked only after a
UID lookup misses. The referenced Spoolman record must exist. A conflicting
embedded ID is rejected when the UID already belongs to another record.

## AFC compatibility

AFC's current Spoolman implementation remains responsible for fetching filament
settings, validating remaining weight, updating lane data, and saving the lane
assignment. This add-on does not patch AFC, replace its Moonraker client, or
maintain a second spool cache. See the [AFC Spoolman documentation](https://www.afcproject.dev/features/spoolman.html?h=spoolman).
