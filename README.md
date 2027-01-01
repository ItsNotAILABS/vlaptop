# vLaptop

**See. Touch. Type. Click the button.**  
A screen kernel for people and for agents.

vLaptop is a virtual machine. `python -m vlaptop` serves SCREEN-KERNEL on `127.0.0.1:8788` and boots the same hardware on Windows, Linux, and macOS: a 320×184 framebuffer, a pointer, a keyboard, and a shell. On Windows, `which=desktop` still drives the physical monitor. Pocket can host the same screen contract. The client talks to either one.

[![GitHub](https://img.shields.io/badge/org-ItsNotAILABS-00ff86)](https://github.com/ItsNotAILABS)
Protocol: `SCREEN-KERNEL/1.2` · stream `pocket.stream.v1` · seat `pro`

## Verbs

| Verb | What it does | People | Agents |
|------|----------------|--------|--------|
| **see** | JPEG of a screen (laptop, TV, a window) | Phone / glasses / TV | `POST /v1/screen/see` |
| **touch** | Tap, hold, drag, scroll at `nx,ny` in 0..1 | Green cursor is the real mouse | `POST /v1/screen/touch` |
| **type** | Click the field you selected, then type | Small box on the phone | `POST /v1/screen/type` |
| **click** | Press a named on-screen button | HUD chrome | `POST /v1/screen/click` |
| **cursor** | Where the mouse actually is | Green circle | `GET /v1/screen/kernel` |
| **embody** | Agent *is* the pointer on that screen | Phone is a human body | `POST /v1/screen/embody` |

Coordinates are always **0..1 of the pixels you see**. Not of the last window tab. `see(nx, ny, nw, nh)` zooms that region. The reply includes the JPEG bytes and the 3×3 matrix from the spec. Values outside 0..1 are refused.

## Hardware

`GET /v1/screen/hardware` returns `vlaptop.hardware.v1`: platform, machine, and the four devices (display, pointer, keyboard, console). The pixels are the product. A phone, a TV, and a Linux box all `see` that framebuffer. Named controls on the board are `Field`, `Run`, and `Console`. `Run` executes the field on this computer. `POST /v1/vcomp/shell` does the same.

```python
from vlaptop import Laptop

pc = Laptop("http://127.0.0.1:8788")
pc.boot("main")
frame = pc.see("machine")
pc.type("echo vlaptop", submit=True)
pc.click("Run")
```

## Why this is its own repo

POCKET is the operator OS. PhoneAI is the phone kernel. **vLaptop is the screen contract** — so a developer can:

1. Drive a real PC from a phone or glasses.
2. Give an agent a personal laptop (workspace + terminals + see/touch/type).
3. Ship a product that is not locked to one chat UI.

This repo is the spec, the client, and the standalone host (`vlaptop.host`). Pocket’s `screen_kernel` is a second host.

## Quick start

```powershell
python -m vlaptop
```

That listens on `127.0.0.1:8788`. Point the client at it, or at Pocket on `8787`.

```python
from vlaptop import Screen

screen = Screen("http://127.0.0.1:8788")
frame = screen.see(nx=0.25, ny=0.25, nw=0.5, nh=0.5)
open("frame.jpg", "wb").write(frame["jpeg"])
```

```python
from vlaptop import Laptop

pc = Laptop("http://127.0.0.1:8787")
pc.boot("main")                   # pro virtual computer, Pocket host
pc.see()                          # JPEG of the laptop
pc.touch("tap", nx=0.42, ny=0.31) # exact mouse
pc.type("search this", nx=0.5, ny=0.12, submit=True)
pc.click("Deploy")
pc.sense()                        # fusion symbols; the brief is stored
pc.remember("Deploy is the ship button")
pc.recall("deploy")
pc.embody("coder")                # this agent wears the live PC
pc.body("see")
```

Auth: same-origin cookie, LAN, or a Pocket session. Hostname is not authority.

## Product seats

- **Human** — PhoneAI Portal, TV → phone, Meta glasses HUD
- **Agent** — vLaptop (`POST /v1/vcomp/open`) plus the same kernel
- **TV** — watch the TV on the phone; taps control that display

## License

MIT. Inventor: Alfredo Medina / ItsNotAI Labs.

## Governed action recovery

On the authenticated [governed seat](PRODUCTION.md) and [Fleet](FLEET.md)
hosts, agents can retain an operation ID before mutation and recover its
original receipt after a lost response or restart. For example,
`pc.remember("saved checkpoint", operation_id=checkpoint_id)` and
`pc.operation(checkpoint_id)`. An uncertain operation cannot be silently
replayed. This is an opt-in governed-host extension, not a change to the
legacy screen kernel or a guarantee of exactly-once external execution.

### Shared Fleet operator portal
The operator portal now supports cursor movement, editor text selection and
navigation, console scrolling, and durable action recovery from a phone or
desktop browser. Fleet grants are seat-scoped and time-limited; observer
grants cannot change seat state. This is a virtual framebuffer workspace,
not a native OS desktop. Native device control remains separate in the
standalone/Pocket host. See [production controls](PRODUCTION.md#virtual-workstation-input).

### Optional owner-local Windows primary display
The separate `python -m vlaptop.local_desktop` service is disabled by default,
requires explicit startup consent, one locally approved foreground application
process, and local operator/observer credentials,
and binds to loopback only. It exposes frame-bound click, move, drag, scroll
and printable literal typing, with durable native input receipts. Windows
physical certification is pending; shared Fleet remains virtual-only. Read
[owner-local setup and limits](PRODUCTION.md#owner-local-native-desktop-optional-windows-only)
before starting it. No internet or phone-device tunnel is provided.


### Optional local research evidence viewport

The [Internet Laptop source repository](https://github.com/FreddyCreates/internet-laptop)
provides a separate, bounded public-reference search module. The optional local
[research evidence viewport](RESEARCH-VIEW.md) consumes its read-only result
contract using this main branch’s existing JPEG and geometry functions. Search
references are untrusted data; this is not a hosted browser, native computer
access, page-content reader, or live-provider certification. The existing
SCREEN-KERNEL host routes and device/agent permissions are unchanged.

### Continuous virtual workstations

See [durable operation archive and receipt continuity](OPERATION-ARCHIVE.md) for the reviewed local virtual-seat journal, exact replay and bounded storage behavior. Native desktop permissions remain separate.

The [virtual writer authority guide](WRITER-FENCE.md) explains the durable local writer generation, cross-process grant admission and recovery boundaries.

The Fleet portal also includes [scoped read-only action history](RECEIPT-HISTORY.md), separate from pending-action recovery.

The virtual framebuffer uses [bounded exact-output frame acceleration](FRAME-EFFICIENCY.md); complete JPEG and authorization contracts remain compatible. [Exact transform acceleration](DCT-EFFICIENCY.md) reduces cache-miss compute and [entropy-span reuse](ENTROPY-EFFICIENCY.md) reduces changed-frame entropy work. [Dense-frame kernel optimization](DENSE-KERNEL.md) removes redundant exact transform and Huffman arithmetic. A [negotiated compact virtual frame](PROTOCOL.md#opt-in-compact-virtual-frame) avoids sending duplicate JPEG bytes.

### Human-reviewed stream interoperability (review)

[Compatibility and lifecycle notes](HUMAN-REVIEWED-STREAM.md) distinguish
native Fleet SCREEN-KERNEL, independently implemented browser computers and
hosted provider handoff. The optional read-only projection does not authorize
remote input, open a browser session, proxy a live-view URL or change host routes.
