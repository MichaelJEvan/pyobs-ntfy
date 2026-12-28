# pyobs-ntfy

A [pyobs](https://github.com/pyobs/pyobs-core) module that sends log messages from the bus to your phone through [ntfy](https://ntfy.sh).

Runs on stock pyobs. Nothing else is needed.

iPhone and Android. No account: the phone subscribes to a topic name and that is all.

## What it does

1. Every pyobs module already puts its log lines on the bus. This module listens.
2. It keeps the lines that are serious enough and come from the modules you name.
3. It posts each one to an ntfy topic.
4. Your phone rings.

It has one job. It reports; it decides nothing and commands nothing.

## What arrives on the phone

| Part | What it is | Example |
|---|---|---|
| Title | The module's name on the bus, and the level | `meridianflip: ERROR` |
| Text | The log line, as written | `indi: parked after the failed flip` |
| Priority | How loud, by level | see below |

| Log level | ntfy priority | On the phone |
|---|---|---|
| CRITICAL | 5, urgent | Banner and sound; can break through Do Not Disturb if you allow it |
| ERROR | 4, high | Banner and sound |
| WARNING | 3, default | Banner and sound |
| INFO | 2, low | In the list, no sound |
| DEBUG | 1, min | In the list, no sound |

## Set it up

### 1. The phone

1. Install the ntfy app.
2. Add a subscription. Type a topic name of your own: long and random, no spaces.
3. Leave the server as `ntfy.sh` unless you run your own.

### 2. A bus account

The module logs in to the bus like any pyobs module, so it needs an account of its own. On an ejabberd server:

```bash
ejabberdctl register ntfy your-bus-host your-password
```

**Make the account before you start the module.** A module that keeps failing to log in can get its address blocked by the bus.

### 3. The settings file

```bash
cp ntfy.example.yaml ntfy.yaml
```

Open `ntfy.yaml` and fill in the topic (the same one as on the phone) and the bus account. `ntfy.yaml` is ignored by git, so the topic and the password never get committed.

### 4. Run it

Either install it:

```bash
pip install -e .
pyobs ntfy.yaml
```

Or run it from this folder without installing:

```bash
PYTHONPATH=$PWD pyobs ntfy.yaml
```

Within a few seconds the phone shows one line: `Listening: ERROR and up from …`. That is the module saying it is up.

## Settings

| Setting | What it is | Default |
|---|---|---|
| `topic` | The ntfy topic your phone is subscribed to. One word. | none, you must set it |
| `server` | The ntfy server. | `https://ntfy.sh` |
| `log_level` | The least serious level that is sent: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. | `ERROR` |
| `senders` | A list of module names. Only their lines are sent. | every module |
| `announce` | Send one line when the module starts. | `true` |
| `token` | An ntfy access token, for a server that asks for one. | none |
| `comm` | The module's own bus account, as in every pyobs settings file. | none, you must set it |

### Three ways to set it

**Only the failures of one module** (how I run it):

```yaml
log_level: ERROR
senders:
  - meridianflip
```

**Every error from every module:**

```yaml
log_level: ERROR
```

**Everything one module says, quiet lines included:**

```yaml
log_level: INFO
senders:
  - meridianflip
```

## Run it as a service

It is an ordinary pyobs module, so whatever starts your other modules starts this one.

**Linux (systemd)**, as `/etc/systemd/system/pyobs-ntfy.service`:

```ini
[Unit]
Description=pyobs-ntfy
After=network-online.target

[Service]
WorkingDirectory=/opt/pyobs/pyobs-ntfy
Environment=PYTHONPATH=/opt/pyobs/pyobs-ntfy
ExecStart=/opt/pyobs/venv/bin/pyobs ntfy.yaml
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

**macOS (launchd):** a job with the same three things: the working directory, `PYTHONPATH` set to this folder, and `pyobs ntfy.yaml` as the program.

## How it behaves

- **It needs the internet.** With the connection down, nothing reaches the phone. The lines are still in each module's own log.
- **The same line again within a minute is counted, not sent.** The count goes out before the next different line: `(last message repeated 3 more times)`. After a minute the same line is news again, so a mount that fails the same way tomorrow rings tomorrow.
- **A burst is cut off.** At most 50 messages wait in line. More are dropped, so a module gone wild cannot fill the memory or the phone.
- **A message is tried three times,** five seconds apart, then given up with a line in this module's own log. A message the server refuses outright (a wrong token, say) is not tried again.
- **It never sends its own lines.** A failed post cannot post about itself.
- **One message every half second at most,** to stay inside the server's limits.

## Things to know

- **The topic is the only lock on a public server.** Whoever knows the name can read the messages. Make it long and random. Keep it out of chat, mail and git.
- **No banner while the ntfy app is on screen.** A phone does not show a banner for the app you are looking at. The message appears in the app's list.
- **Do Not Disturb and Focus modes hold notifications back** unless you let ntfy through. Worth checking before you rely on it at night.
- **Every line a module logs at the chosen level is sent.** The module does not know which lines you think are important. Choose `log_level` and `senders` so that what arrives is what you want to be woken for.

## If something is wrong

| What you see | What it means |
|---|---|
| `No module named 'pyobs_ntfy'` | Not installed and `PYTHONPATH` not set. See "Run it". |
| A login or authentication error at start | The bus account is missing or the password is wrong. Stop the module and fix it before starting again. |
| It starts, but no "Listening" line on the phone | The topic in `ntfy.yaml` and the topic in the app are not the same, or the phone has no connection. |
| "Listening" arrives but errors do not | `senders` names the wrong module, or `log_level` is higher than what the module logs. |
| `ntfy did not take a message` in the log | The ntfy server could not be reached or refused the message; the reason is in the same line. |

## How it is built

It follows pyobs-core's own `Matrix` module: the same listening for `LogEvent`, the same bounded queue, the same one-at-a-time sending. Only the destination differs.

Needs pyobs-core 2.8 or newer. No other dependency: the HTTP library it uses already comes with pyobs-core.

## Tests

```bash
python -m pytest
```

26 tests, on a stand-in bus and a stand-in ntfy server on your own machine. Nothing leaves the computer and no phone rings.

## Licence

MIT.
