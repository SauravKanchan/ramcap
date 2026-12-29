The first release of `ramcap`: run a command with a memory cap, and stop it, with everything it started, when their total memory passes the cap.

```sh
ramcap 500MB python3 script.py
```

## Install

You need an Apple Silicon Mac with macOS 15 or later.

- **Homebrew:** `brew install SauravKanchan/tap/ramcap`
- **Download:** follow [the steps in the README](https://github.com/SauravKanchan/ramcap/blob/v0.1.0/README.md#download). The program is not signed with an Apple developer certificate, so macOS blocks it if you download it with a browser. The README explains what to do.

## What it does

- Counts the memory of the command and all its child processes, ten times a second, using the same figure as Activity Monitor.
- Over the cap, asks the processes to stop, and after 2 seconds forces any that are left. It then exits with status 122.
- Otherwise passes the command's own exit status through.
- Checks a process's identity in the kernel before each signal, so a reused process ID is never hit by mistake.

## Known limits

`ramcap` is a safety net, not a hard wall.

- A program that allocates very fast can pass the cap before it is caught. In a worst-case test under a 100 MB cap, one reached between 460 MB and 1.2 GB.
- It cannot measure or stop processes of other users, such as those started with `sudo`.
- It can miss a child whose parent started and ended between two checks.
- When the command ends, background processes it left behind run on without a cap.

The README has [the full list](https://github.com/SauravKanchan/ramcap/blob/v0.1.0/README.md#limits).

## Tested on

macOS 15.7 on an M3, and GitHub's macOS 15 Apple Silicon runner. No other system has been tried. `ramcap` is written in [Blood](https://blood-lang.org) 0.0.26, which is itself an early, pre-alpha language.
