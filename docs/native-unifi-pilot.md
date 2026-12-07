# Native UniFi VPN/PBR pilot (disabled-only)

The authenticated local administrator panel exposes staging, preview,
explicitly confirmed disabled creation, inspection and guarded removal.
Both the native Hiddify tab and the companion page provide this flow.
The installer creates no VPN Client or PBR objects, and these UI actions never
enable them. Physical gateway object creation remains to be verified.

## Concrete API operations

The local-only adapter in src/hiddify_unifi/unifi_api.py connects to
127.0.0.1:8081 and supports only these endpoints:

| Action | Local UniFi Network endpoint |
| --- | --- |
| Read networks / clients | GET /api/s/default/rest/networkconf |
| Create **disabled** native WG client | POST /api/s/default/rest/networkconf |
| Delete owned client | DELETE /api/s/default/rest/networkconf/{id} |
| Read PBR policies | GET /v2/api/site/default/trafficroutes |
| Create **disabled** PBR | POST /v2/api/site/default/trafficroutes |
| Delete owned PBR | DELETE /v2/api/site/default/trafficroutes/{id} |

The backend includes only session identity/CSRF metadata supplied by a
previously authenticated local UniFi admin panel. No caller-supplied arbitrary
API paths, admin credentials, cookies or reverse proxy URLs are accepted.
The installed Hiddify panel exposes only these scoped, authenticated operations.

## Provisioning transaction

NativePilot.plan(slot, name, kind, value) verifies:

1. Locally staged bridge keys and their 0600 digest/ownership marker.
2. Actual native WireGuard client identity via UDAPI; stale or foreign
   entries cause refusal, even if names match.
3. No existing profile with hiddify-unifi-{slot}.conf filename.
4. Existing active native VPN client count below the known four-active limit.
5. Existing enabled PBR has no overlapping all-traffic target.
6. Exactly one specific target is selected:
   NETWORK with an existing corporate/vlan-only network ID, or
   CLIENT with an explicitly chosen client MAC.
   **ALL_CLIENTS is intentionally unsupported.**

NativePilot.apply_disabled(..., confirmed=True) creates the native VPN client
first with enabled=false, then creates the PBR with enabled=false and
kill_switch_enabled=true. Neither operation automatically routes traffic.

Before proceeding it verifies each returned ID and reads the created record
back. A private 0600 journal records partial progress, including owner
marker and object IDs; a second apply is rejected until reconciliation.

If an API call is ambiguous (e.g. a timeout after the server accepted a
request), the code does NOT blindly retry, guess IDs or delete an unknown
resource. The journal and any disabled resources stay for manual inspection.

## Read-only reconciliation

NativePilot.inspect(slot) inventories the actual Network and PBR objects
against the private journal. It returns only sanitised states such as
`ready-disabled`, `incomplete` or `manual-review`, never keys, network
object IDs or the raw UniFi payload. A missing or ambiguous object is not
silently adopted; the admin UI presents a manual-review state instead.

## Rollback

NativePilot.rollback_disabled(..., confirmed=True) first confirms:

- Journal ownership and unchanged local staged config digest
- Exact stored native profile ID, owner marker, purpose, VPN type, disabled state
- Exact PBR ID, owner description, target, kill switch and disabled state
- No additional foreign PBR rules reference the profile
- No native cryptographic identity conflict

Only then delete the owned PBR and verify it disappeared, followed by the
owned native VPN client. A crash partway through rollback can be retried
using the remaining journal, but **changed or active resources refuse removal**.

## Not implemented yet

- Actual enabling/disabling VPN clients or PBR rules
- Production validation of bridge listener lifecycle and supervisor
- UniFi OS and Network 11.1.61 hardware validation
- Automatic rollback of already-enabled policies, if later supported
- Production release with verified live LAN routing

Use the authenticated UI and review its exact LAN and profile preview before
confirming disabled object creation. Creating these objects does not install
or start the native dataplane. Do not enable them until the gateway runtime
has been separately validated. CI uses a mock Network API.

## Test coverage

Offline tests: tests/test_unifi_api.py, tests/test_unifi_pilot.py and
tests/test_web_panel.py. UI behavior checks are in scripts/test_native_ui.js
and scripts/test_standalone_ui.js.

Run:
    python3 -m unittest discover -s tests -v

These tests simulate a UniFi Network backend and verify: read-only planning,
disabled create, readback, duplicate refusal, key mismatch, occupied active
client slots, overlapping PBR, strong kill-switch field, partial write
failures, abort on changed/active objects, scoped rollback and no secret
leakage.

References:
- https://help.ui.com/hc/en-us/articles/16357883221015-UniFi-Gateway-WireGuard-VPN-Client
- https://help.ui.com/hc/en-us/articles/12566175125783-UniFi-Gateway-Policy-Based-Routing
- https://github.com/iskyneon/amnezia-unifi/blob/main/src/panel_common.py

