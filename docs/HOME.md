# Home routines: "I'm home", "goodnight", "I'm leaving"

One phrase runs the whole house: the AC (through the phone's IR blaster), the phone (do not disturb,
ringer, alarm), the PC (lock, volume, screen), music, lights and plugs (Home Assistant), and the Amazon
Echo. The code is `core/home/` and the voice tool is `plugins/home_routines.py`.

## Try it

| Say | What happens |
|---|---|
| "Jarvis, goodnight" | AC to 26, music paused, phone on do not disturb, PC locked, "goodnight" |
| "I'm home" | AC on, phone back to normal, a welcome, then what came in while you were out |
| "I'm leaving" | AC off, music paused, PC locked |
| "Good morning" | AC off, phone off do not disturb, your morning briefing |
| "What does goodnight do?" | the steps on screen, with how Jarvis understood each one |
| "Add 'alarm 7:30' to goodnight" / "take the AC out of leaving" | edit a routine |
| "Make a movie routine: lights off, AC to 24, phone silent" | a new routine |
| "Run goodnight at 23:30 on weeknights" | a timed run (skipped, not run late, if the PC was asleep) |
| "Run home when I get home" / "don't run leaving by itself" | presence trigger on or off |
| "Am I home?" / "what ran last?" | presence and the last run's results |

The four starter routines exist from the start; the first time you change one it is saved to
`memory/home_routines.json` on the hub, and your other PCs use that one (see "The same from every device").
"Reset goodnight" brings the starter back.

### Steps Jarvis does by itself

`AC on` · `AC off` · `AC to 24` · `AC cool mode` · `phone on do not disturb` · `phone do not disturb off` ·
`phone silent | vibrate | normal` · `alarm 7:30` · `phone volume 40` · `lock the phone` · `lock the pc` ·
`pc volume 30` · `mute` · `screen off` · `brightness 40` · `study mode` (any Jarvis mode) · `pause music` ·
`resume music` · `play lofi on spotify` · `bedroom light off` · `desk lamp on` · `scene movie` ·
`wait 5 minutes` · `say welcome home` · `echo say dinner is ready` · `alexa routine lights off`

Anything else ("tell me anything urgent in my email") is handed to Jarvis to do with its normal tools.
That part needs the voice session to be connected; the steps above don't.

How this differs from protocols: a protocol gives every step to the model. A home routine does the
usual home steps itself, so it still works at 23:30 with nobody talking, when your phone leaves, or when
Alexa asks, and it costs no model calls.

## The AC needs the phone in the room

The phone's IR blaster is the AC remote, so the AC only reacts when the phone is in the room and
pointing roughly at it. When "leaving" runs because the phone left home, the phone is already in your
pocket outside. So **on arrive/leave triggers the AC steps are skipped**, and the results say so. Saying
"I'm leaving" before you go, or "I'm home" once you're in the room, does run them.

The AC codes themselves come from `plugins/aircon.py` (save them with "save this code as AC on: …").

For an AC that switches off after you've left, the room needs its own IR blaster: a Wi-Fi one (Broadlink
RM4 mini, about S$30, through Home Assistant) or an IR LED on the Raspberry Pi hub. Then tick
"An IR blaster stays in the room" in ⚙ → PLUGIN SETTINGS → HOME ROUTINES.

## Arriving and leaving, from the phone's Wi-Fi

The Jarvis app (this version or later) tells the PC whenever the phone joins or leaves Wi-Fi, with its
Wi-Fi address. The phone counts as home when that address is on the home network: the PC's own network
by default, or what you type in HOME ROUTINES (for example `192.168.1.0/24`). It reads no SSID and needs
no location permission.

* **Leaving** runs after the phone has been off home Wi-Fi for 10 minutes, so a Wi-Fi blip in the
  bathroom doesn't lock your PC.
* **Arriving** runs only after you've been away at least 15 minutes.
* The first report after a restart only sets the state; nothing runs.
* This needs a computer that is on: the PC in hub mode, or a Raspberry Pi (HUB.md).

It is **off until you tick** the first box in HOME ROUTINES. The phone app also has its own place
triggers (Protocols → automation: "arrive home → …", from the phone's location). Use one or the other
for arriving and leaving: a place trigger that says "I'm home" runs this same routine, so with both on it
would run twice.

## The Amazon Echo

An Echo can't be a raw microphone or speaker for other software (Amazon doesn't expose its audio), but
it works with Jarvis in three ways.

### 1. The Echo speaks for Jarvis, and runs Alexa routines (Voice Monkey)

[Voice Monkey](https://voicemonkey.io) is an Alexa skill with a web API.

1. Alexa app → Skills → enable **Voice Monkey**, and sign in at voicemonkey.io.
2. There, copy your **API token** and the **device id** of your Echo (Devices → your Echo as a speaker).
3. In Jarvis: ⚙ → PLUGIN SETTINGS → HOME ROUTINES → paste both, then **TEST ECHO**. The Echo says
   "Jarvis is connected to this Echo."

Now `echo say dinner is ready` works as a routine step, and "make the Echo say …" works by voice.

To run an **Alexa routine** from Jarvis (for anything only Alexa controls, like an Alexa plug or music on
the Echo): in Voice Monkey make a *Routine Trigger* device; in the Alexa app make a routine
"When: Smart Home → that trigger device"; in HOME ROUTINES add `lights off = <trigger device id>`. Then
`alexa routine lights off` is a step.

### 2. "Alexa, tell Jarvis goodnight" (your own private skill)

1. [developer.amazon.com/alexa/console/ask](https://developer.amazon.com/alexa/console/ask) → **Create skill**:
   name "Jarvis", type **Custom**, hosting **Provision your own**, template "Start from scratch".
2. **Interaction model → JSON editor**: paste `docs/alexa-skill.json`. Save, then **Build**.
   (If the console refuses the one-word invocation name, use "home jarvis".)
3. **Endpoint**: the skill needs a public HTTPS address on port 443. Tailscale Funnel gives one, for just
   this path, in an admin terminal on the hub PC:

   ```
   tailscale funnel --bg --set-path /api/home/alexa https+insecure://localhost:8000/api/home/alexa
   ```

   The endpoint is `https://<your-pc>.<tailnet>.ts.net/api/home/alexa`; choose "My development endpoint
   is a sub-domain of a domain that has a wildcard certificate". Funnel makes **everything on port 443**
   public, so if the phone reaches Jarvis through "Tailscale HTTPS" (`tailscale serve` on 443), move that to
   another port first (`tailscale serve --bg --https=8443 8000`) and re-pair the phone; never funnel the
   whole dashboard.
4. Copy the **skill id** (amzn1.ask.skill.…) into HOME ROUTINES.
5. **Test** tab → enable for Development. Your Echo now has the skill.

Jarvis checks every request: Amazon's signature and certificate chain, the 150-second timestamp window,
and that it is for your skill id. Anything else gets a 400/403 and nothing runs.

Then say: "Alexa, tell Jarvis goodnight", "Alexa, ask Jarvis to run the movie routine", or
"Alexa, ask Jarvis can you turn the volume down" (anything after *please / can you / could you* goes to
Jarvis like a typed command; Alexa answers "Passing it to Jarvis", and Jarvis answers on the PC).

**Without "tell Jarvis"**: in the Alexa app make a routine "When you say: goodnight" → Add action →
**Customised** → type `tell jarvis goodnight`. Now "Alexa, goodnight" runs Jarvis's goodnight too.

### 3. The Echo as the PC's speaker

The simple one: say "Alexa, pair" and connect it as a Bluetooth speaker in Windows. Jarvis then talks
through the Echo.

## A webhook (Home Assistant, Tasker, IFTTT, a desk button)

"Jarvis, set up home routines" shows the home key. Then:

```
POST https://<pc>:8000/api/home/run
X-Home-Key: <the key>
{"routine": "goodnight"}
```

Wrong keys are throttled like logins. Inside the tailnet this needs nothing else; from the internet use
the Funnel above with `--set-path /api/home/run` as well.

## AC on autopilot (`plugins/ac_comfort.py`)

| Say | What happens |
|---|---|
| "Is the AC on?" | what Jarvis last told it, since when, today's hours and cost |
| "How much has the AC cost this month?" | hours, kWh and S$ (today, week, last month, year), per day on screen |
| "Every weeknight at 22:30 set the AC to 25" | a repeating plan |
| "AC on at 6pm on weekdays, only if it's above 30" | a plan that checks the room (or outside) first |
| "Cool the room before I'm home at 7" | AC on 20 minutes before, once |
| "AC sleep curve from 24, off at 7" | 24 now, a degree warmer each hour up to 27, off at 7 |
| "Keep the room at 25 until 7" | holds the room temperature with a thermometer (below) |
| "Pause the AC plans" / "what are my AC plans?" / "delete plan 2" | manage them |
| "The AC is actually off" | corrects what Jarvis thinks, sends nothing |
| "Make it a bit cooler" / "warmer" | one degree from the last setpoint, to the next saved code |
| "Is the AC costing more than last month?" | this month so far vs the same days last month |
| "When did I clean the AC filter?" / "I cleaned the AC filter" | reminder after 250 running hours |

An IR AC never answers, so "on" means "the last code Jarvis sent". Every send through `aircon` is
recorded in `memory/ac_state.json`, which is also the energy log.

**Energy** is running hours × the AC's power × the tariff. Set the power (kW, from the label; 1.0 if
unsure) and price in ⚙ → PLUGIN SETTINGS → AC COMFORT. The default price is S$0.3116/kWh, the SP Group
household rate with GST for Oct–Dec 2026; change it each quarter. Colder setpoints count about 4% more
per degree below 25 °C. It is an estimate; a smart plug can't measure a hard-wired AC.

**Holding a temperature** needs a room thermometer in Home Assistant (any temperature sensor). Every 10
minutes Jarvis compares the room with the target and moves the setpoint one degree using your saved
`temp_<n>` codes. Outdoor temperature comes from Open-Meteo (free, no key) for the latitude/longitude set
there, Singapore by default.

**Safety nets**: after 8 hours on (`warn_hours`) Jarvis mentions it once; `auto_off_hours` (off by
default) turns it off. A plan missed by more than 15 minutes is skipped, never run late. Plans stay on
this computer (`memory/ac_plans.json`), because two PCs would otherwise both fire them.

All of this needs the phone in the room, like any AC command.

## Scenes from how the room looks now (`plugins/home_scenes.py`)

"Save this as movie night" snapshots every light (on/off, brightness, colour). "Save everything and the
AC as reading" adds switches, fans and the AC's setting. "Movie night" or a routine step "scene movie
night" brings it back; Home Assistant's own scenes still work the same way, saved scenes are checked
first. Scenes sync between your PCs.

## Is everything working? (`plugins/home_health.py`)

"Is everything OK at home?" checks Home Assistant (reachable, devices offline, batteries under 20%,
sensors stuck for 3 days), the phone's IR blaster and AC codes, the room thermometer and the Echo set-up.
Once a day (09:30) it checks by itself and tells you only what is new. "Ignore the hallway sensor" leaves
one out.

## What's using electricity (`plugins/home_energy.py`)

Smart plugs with energy monitoring (Tapo P110, Shelly Plug…) in Home Assistant. "What's using power right
now?", "how much did the PC plug use this week?", "what used the most electricity this month?" (the AC's
estimate is included), and "what's on standby?" with what standby costs a year. Same price per kWh as
AC COMFORT.

## Watching the house (`plugins/home_watch.py`)

* **Away watch**: "watch the house" (or "whenever I'm out", which follows home routines' presence). A
  door, window or motion sensor that trips sends an urgent phone notification.
* **Vacation lights**: lights you pick go on and off at random between 18:45 and 23:30 while you're away.
* **Damp guard**: with a humidity sensor, a mention when the room has been above 70% for three hours, and
  optionally the AC's `dry` code by itself while you're home.

Set up in ⚙ → PLUGIN SETTINGS → HOME WATCH.

## Other IR remotes: TV, fan, speaker (`plugins/ir_remote.py`)

The phone's IR blaster can be any remote. Save a code per button ("save this as the TV power button:
0000 006D …"), then "TV power", "TV volume up 3 times", "fan speed up". "Bedroom fan off" and "tv off"
in a routine go to Home Assistant first and fall back to a saved IR remote of that name. Many TVs and fans
have only a power toggle; then "off" presses power and says so.

## The home page (`/home`)

Say "open the home dashboard", press Home on the phone page, or SYSTEMS → Home hub → Open in the phone app. It
shows the AC (on, off, temperature, timers, hours and cost), the other remotes, routines, lights and plugs, what
needs attention around the house, and Jarvis's own health. Left open on a tablet it keeps itself up to date.

"Needs a look" at the top lists what the hub missed while it was off, with a button to do it now.

Locks, alarms and garage doors are not on it: those stay with the voice tools, which ask first.

## Adding the AC's codes, or any remote's

Home page → Add AC codes (or Add a remote). It reads:

| What | Notes |
|---|---|
| A SmartIR `climate` file for the model | best: every temperature. Broadlink base64 and raw codes are converted |
| A Flipper Zero `.ir` file | raw, NEC, Samsung and Sony buttons; anything else is listed as skipped, not guessed |
| A GitHub link to either | only GitHub links are opened |
| A pasted list, `off: 0000 006D …` per line | Pronto hex or raw `38000,on,off,…` |

Stand in the room with the phone pointed at the AC, press Try on a few, untick what it ignores, and save. By
voice, "save these as my AC codes" with the file's text or link does the same without the trying.

## The same from every device (`core/home/link.py`)

One computer, the hub, keeps the AC's state, timers, plans, routines and codes. "AC to 24" on the laptop is asked
of the hub, which sends it through whichever phone is linked to it. A routine runs on the PC you are at, so "lock the pc" is
that PC, with the hub's version of its steps; timed and arriving/leaving runs happen on the hub only. What was saved on
the laptop before moves to the hub the first time they talk. If the hub is off, the laptop does it by itself; if the
hub's answer got lost halfway, Jarvis says so instead of sending it twice. When the phone switches the AC with no PC
around, it tells the PC afterwards.

The two PCs find each other through device sync, which also carries their key (always encrypted). Each message is
sealed with it, works once and expires after 5 minutes, and only these home tools and the phone (below) can be asked for.

## With no computer on, the phone does it (`core/home/phone_clock.py`)

Each time the phone links, it gets the timed routines, AC plans and AC timers. At the time, it asks whether the
computer that runs them is there. If not, it does its own steps (AC, remotes, do not disturb, ringer, alarm, volume,
lock), shows what is left for the PC, and tells the PC afterwards, which puts it in the routine's history.

- **Never twice.** Each timed run has a name both sides know. The phone answers "already done" for what it did, and
  leaves alone what a PC has begun. A step that failed on the phone is still open to the PC.
- **Never the AC on late.** Up to 15 minutes late is fine; after that the phone offers it ("Do it now"). Only a missed
  "AC off" is still sent, up to 12 hours late, unless the AC was used since.
- **Only at home.** AC and remote steps need the phone on the hub's Wi-Fi (or the networks set with `home_networks`).
  In another time zone it runs nothing by itself.
- **Not on the phone:** plans with "if it's above 30", holding a room temperature, lights and anything on the PC.
- "Goodnight" said to the phone with no PC runs the same way. Switch and list: PROTOCOLS, *Home routines*.

## The phone, from any PC

The phone holds one link, to the hub. Your other PCs use it from there (`core/home/phone_relay.py`): messages, calls,
contacts, photos and files both ways work as if it were linked to the PC you're at.

- The question before a call or a text comes on the PC you asked, and the hub hears nothing until you say yes.
- Only computers that joined your sync can ask; they share the key the messages are sealed with. The hub passes the
  phone's answers on without writing them down.
- A file a PC asked for comes to that PC. Something shared from the phone stays on a hub that is a PC, and goes to the
  PC in use when the hub has no screen. It waits there for a week. Lecture notes recorded on the phone go the same way
  and wait for three months.
- "Carry on on my phone" and "carry on at my PC" work as well. Only the last lines travel, never sound, and the hub
  doesn't write them down. Said to the phone, it means the PC used in the last minute.

## Moving to the Raspberry Pi

The same code runs there without a window (`core/box.py`), and the home moves over in one step, phones included. Steps,
and what stays with the PCs: HUB.md, "The Raspberry Pi as the hub".

## Testing

```
python -m core.home._tests
python -m core.home._phone_clock_tests   # timed routines on the phone
python -m core.home._link_tests
python -m core.home._move_tests          # the home moving to another hub and back
python -m core.home._relay_tests         # a PC using the phone that is linked to the hub
python -m core._box_tests                # the hub without a screen
python -m plugins._tests_smart_home
```

No phone, Echo or network needed.
