# Yasss for Home Assistant

Connects Home Assistant to a [Yasss](https://github.com/asibin) media server:

- **Your TVs as media players.** Every TV running the Yasss app shows up with what it
  plays, its poster and position, and can be paused, resumed, stopped, sought, or told to
  play a title.
- **Show on TVs.** A `yasss.notify` action puts a notification on every TV, with a
  camera's live picture if you name one. Playback carries on underneath it. Made for
  doorbells.

## Install

With [HACS](https://hacs.xyz):

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/asibin/yasss-homeassistant`,
   type **Integration**.
2. Find **Yasss** in HACS and download it, then restart Home Assistant.

By hand: copy `custom_components/yasss` into your Home Assistant's `config/custom_components/`
and restart.

## Set up

You need a token from the Yasss server: on its admin page, **Access → New token**, name it
"Home Assistant", and copy it (it is shown once).

A Yasss server on your network announces itself, so Home Assistant offers it under
**Settings → Devices & services → Discovered**. Press **Add** and paste the token.

Or add it yourself: **Add integration → Yasss**, with the server's address, such as
`http://192.168.1.10:8080`, and the token. If the server moves, Home Assistant offers to
follow it when it announces itself at the new address; confirm only if you know its address
changed, since anyone on the network can announce a server. The token is sent to the new
address only after you confirm. **Reconfigure** on the entry changes the address by hand.

There is nothing to configure in YAML. If the token is revoked, or the server starts requiring
sign-in and the entry has none yet, Home Assistant asks for a new one under **Settings →
Devices & services**.

## Show on TVs

```yaml
action: yasss.notify
data:
  title: Someone is at the door
  camera: camera.front_door
  duration: 20
  position: top_right
```

| Field | |
| --- | --- |
| `title` | Required, up to 100 characters. |
| `message` | Up to 300 characters under the title. |
| `camera` | A camera entity. The TVs show its live picture for the notification's duration. |
| `image_url` | A picture to show instead of a camera; each TV loads it itself. |
| `duration` | 3 to 300 seconds; 20 by default. |
| `position` | `top_right` (default), `top_left`, `bottom_right` or `bottom_left`. |
| `config_entry_id` | One server, when you have several; every server when left out. |

The camera's picture is read by the Yasss server through its own Home Assistant
connection (`HOMEASSISTANT_URL` and `HOMEASSISTANT_TOKEN` in the server's settings), and
the TVs get it from the server. Home Assistant's token is never sent to a TV. Without that
connection a camera notification shows its text only.

### Doorbell

```yaml
alias: Doorbell on the TVs
triggers:
  - trigger: state
    entity_id: binary_sensor.front_door_visitor
    to: "on"
actions:
  - action: yasss.notify
    data:
      title: Someone is at the door
      camera: camera.front_door
      duration: 20
mode: single
```

## Media players

| State | When |
| --- | --- |
| Off | The TV's app is not connected to the server. |
| Idle | Connected, playing nothing. |
| Playing / Paused | From the TV's last progress report. |

`media_player.play_media` takes a Yasss item ID as `media_content_id` (the ID in the
address of a title's page in the Yasss admin) and plays it from its saved place.

The TVs are read every 5 seconds.

## Security

Every request carries the token, and only to the server's own address: pictures are
fetched by the integration itself from that address, never from elsewhere. The token is
stored in Home Assistant's config entry, like other integrations' credentials, and never
logged. The integration talks only to the address you gave or the one the server
announced, and sends nothing anywhere else. The server's connection is plain HTTP on a
home network: do not expose its port to the internet.

## Development

```sh
python3.14 -m venv .venv
.venv/bin/pip install --require-hashes --no-deps -r requirements_test.lock
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## License

MIT
