# ramcap

[![Latest release](https://img.shields.io/github/v/release/SauravKanchan/ramcap?label=release&color=blue)](https://github.com/SauravKanchan/ramcap/releases/latest)
[![Version in the Homebrew tap](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2FSauravKanchan%2Fhomebrew-tap%2Fmain%2FFormula%2Framcap.rb&search=download%2F%28v%5B%5E%2F%5D%2B%29%2F&replace=%241&label=homebrew&color=blue)](https://github.com/SauravKanchan/homebrew-tap)
[![Needs macOS 15 or later on Apple Silicon](https://img.shields.io/badge/macOS-15%2B%20on%20Apple%20Silicon-blue)](#requirements)
[![Blood version needed to build from source](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2FSauravKanchan%2Framcap%2Fmain%2Fpackage.blood&search=toolchain%3A%20%22%28%5B%5E%22%5D%2B%29%22&replace=%241&label=blood&color=blue)](#build-from-source)
[![MIT licence](https://img.shields.io/github/license/SauravKanchan/ramcap?label=licence&color=blue)](LICENSE)
[![Written in Blood](https://awesome-blood.com/badges/written-in-blood.svg)](https://awesome-blood.com/)

Run a command with a memory cap. If the command and everything it started use more memory than you allow, `ramcap` stops them all.

```console
$ ramcap 200MB -- python3 leak.py
ramcap: stopped the command: it was using 206 MB, over the 200MB cap
$ echo $?
122
```

One runaway build, test run or script can push a Mac deep into swap and make it unusable. macOS offers no simple way to cap the memory of a command together with its child processes, so `ramcap` watches from the outside and steps in.

It is a safety net, not a hard wall: it checks ten times a second, so a very fast allocation can pass the cap before it is caught. See [Limits](#limits).

## Requirements

macOS 15 or later on Apple Silicon. Tested on macOS 15.7 with an M3 and on GitHub's macOS 15 runner; no other system has been tried.

## Install

### Homebrew

```sh
brew install SauravKanchan/tap/ramcap
```

### Download

These commands fetch the latest release, check it, and put `ramcap` in `~/.local/bin`:

```sh
curl -fsSLO https://github.com/SauravKanchan/ramcap/releases/latest/download/ramcap-macos-arm64.tar.gz
curl -fsSLO https://github.com/SauravKanchan/ramcap/releases/latest/download/ramcap-macos-arm64.tar.gz.sha256
mkdir -p ~/.local/bin
shasum -a 256 -c ramcap-macos-arm64.tar.gz.sha256 &&
  tar -xzf ramcap-macos-arm64.tar.gz &&
  mv ramcap-macos-arm64/ramcap ~/.local/bin/
```

If you download it with a browser instead, macOS blocks `ramcap` the first time, because it is not signed with an Apple developer certificate. To allow it, open System Settings > Privacy & Security, scroll down, click **Open Anyway**, and run `ramcap` again.

If your shell cannot find `ramcap`, add this line to `~/.zshrc` and open a new terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

To uninstall, run `rm ~/.local/bin/ramcap`.

### Build from source

You need Xcode Command Line Tools and [Blood](https://blood-lang.org) **0.0.26**. Blood is pre-alpha and changes often, so other versions may not compile this code. `package.blood` pins the version.

Install the pinned compiler. The installer checks the download's SHA-256 and writes only to `~/.blood`:

```sh
curl -fsSL https://blood-lang.org/install.sh -o install.sh
sh install.sh --version 0.0.26
export PATH="$HOME/.blood/bin:$PATH"
```

Then get the code and build `ramcap`:

```sh
git clone https://github.com/SauravKanchan/ramcap.git
cd ramcap
blood build -o ./ramcap --release
```

To run it from any folder, link it into a directory on your `PATH`, such as `~/.local/bin`:

```sh
mkdir -p ~/.local/bin
ln -sf "$PWD/ramcap" ~/.local/bin/ramcap
```

The link always points to your latest build, so keep this folder where it is.

## Usage

```
ramcap SIZE [--] COMMAND [ARGS...]
ramcap --help
ramcap --version
```

`SIZE` is a number and a unit: `300MB`, `1.5G`, `512K`. The unit is `K`, `M`, `G` or `T`, optionally followed by `B` or `iB`, in any case. Units are powers of 1024, as in Activity Monitor.

```sh
ramcap 3GB -- python big_job.py
ramcap 1.5G make -j8
ramcap 500MB -- sh -c 'generate | sort > out.txt'   # caps the whole pipeline
```

The command uses your terminal, input, output and environment directly, and Ctrl-C and Ctrl-Z work as usual. `ramcap` prints nothing unless something goes wrong, and then only to standard error, once the command has ended.

### Exit status

| Status | Meaning |
|---|---|
| the command's own | The command ended by itself |
| 128 + N | Signal N ended the command, for example 137 for `SIGKILL` |
| 122 | The cap was hit and the command was stopped |
| 125 | `ramcap` itself failed or was used wrongly |
| 126 | The command could not be run |
| 127 | The command was not found |

If the command dies of Ctrl-C, `ramcap` ends by the same signal, so that shell loops stop too. The shell shows this as 130.

## How it works

Every 100 ms, `ramcap` lists the processes on the machine, picks out those that belong to the command, and adds up their memory. When the total passes the cap, it:

1. sends `SIGTERM` to each of them, so that they can clean up;
2. after 2 seconds, sends `SIGKILL` to any that are left, including new ones, until none remain.

**Which memory is counted.** `ramcap` uses the *physical footprint*, the figure in Activity Monitor's Memory column. Resident size, which many tools report, is a poor basis for a cap on macOS. It drops when the system compresses or swaps out memory, so a runaway program can look smaller just as the machine runs short. It also counts shared library pages once for every process, which inflates a total. The footprint includes compressed and swapped memory and leaves out those shared pages.

**Which processes are stopped.** macOS reuses process IDs, so a PID alone cannot safely say what to stop. `ramcap` follows the kernel's unique process IDs, which are never reused. A process belongs to the command if its parent did, even if that parent has since ended or the process has moved to a new session. Signals go through a system call that names both the PID and its version, so the kernel refuses to deliver one if the PID now belongs to another process.

The unique IDs come from `PROC_PIDUNIQIDENTIFIERINFO`, which is in Apple's open-source kernel but not in the public SDK. A future macOS could change it.

## Overhead

Measured on an Apple M3 with macOS 15.7 and about 500 running processes:

| | |
|---|---|
| CPU while watching | 0.4% to 1.0% of one core |
| Memory | 2 to 6 MB |
| Added start time | 1.3 to 1.7 ms |
| Program size | 505 KB |

`ramcap` checks every process on the machine, so the CPU cost grows with their number.

## Limits

**Memory can pass the cap before it is caught**
- A program can allocate a lot within 100 ms. In a worst-case test, one that filled memory as fast as it could reached between 460 MB and 1.2 GB under a 100 MB cap. A steadier program was stopped at 206 MB under a 200 MB cap.
- During the 2-second grace period, a program that ignores `SIGTERM` can keep growing.

**Some processes are missed**
- If a program starts a child and ends within the same 100 ms, that child cannot be traced back to the command. Programs that deliberately detach themselves often do this.
- Processes of other users, such as those started with `sudo`, cannot be measured or stopped. `ramcap` says so when the command ends.
- macOS can do work on a program's behalf in system services. That memory is not counted.
- When the command itself ends, `ramcap` ends too, and background processes it left behind run on without a cap.
- If `ramcap` is killed with `SIGKILL`, the command runs on without a cap.

**Signals and job control**
- `ramcap` passes on `SIGTERM`, `SIGHUP`, `SIGINT`, `SIGQUIT`, `SIGUSR1` and `SIGUSR2`. A signal sent to the whole job, such as `kill %1`, reaches the command twice: once directly and once through `ramcap`.
- Sending `SIGINT` or `SIGQUIT` to a foreground `ramcap` with `kill` has no effect, because it cannot be told apart from Ctrl-C, which the command receives directly.
- While a job is suspended with Ctrl-Z, `ramcap` is too. A child process that keeps running during that time is not capped until the job resumes.
- If the command suspends itself with `SIGSTOP`, the shell does not get the terminal back. This includes one `ramcap` running inside another.

**Arguments** must be valid UTF-8.

## Tests

The end-to-end tests need Python 3.9 or later, and nothing else. They run the built program with caps of 100 to 200 MB, and only signal processes they started.

```sh
blood test                        # unit tests
blood build -o ./ramcap --release
python3 tests/test_ramcap.py      # end-to-end tests, about 30 seconds
```

They cover exit codes, input and output, child and grandchild processes, both kinds of stop, signals, Ctrl-C and Ctrl-Z.

## Licence

[MIT](LICENSE)
