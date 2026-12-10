# Private reader: your phone, over Tailscale

The private reader is the FastAPI dashboard on your PC. It shows everything the
public demo shows, plus the text of free articles and "Open via library" links.
[Tailscale](https://tailscale.com) (free personal plan) lets your phone reach it
without opening anything to your network or the internet.

All commands are PowerShell, run from the project folder.

## 1. Set up the dashboard (once)

Add your library, if you use one:

```powershell
Copy-Item configs\library.example.yaml configs\library.local.yaml
```

Then edit `configs\library.local.yaml`. It is git-ignored. Put only the library's
name and access pages in it, never a card number.

Build the frontend (repeat after pulling frontend changes):

```powershell
cd frontend; npm ci; npm run build; cd ..
```

Try it, then open http://localhost:8001 on the PC:

```powershell
.venv\Scripts\python.exe -m harvester serve
```

It listens on `127.0.0.1` only. Keep it that way: don't pass `--host 0.0.0.0`.

## 2. Keep it running

This registers a task that starts the dashboard, without a window, when you sign
in. Stop the copy from step 1 first (Ctrl+C), and the Docker `api` container if
you use it, since both use port 8001.

```powershell
$dir = (Get-Location).Path
$action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $dir -Argument "-NoProfile -WindowStyle Hidden -Command `".venv\Scripts\python.exe -m harvester serve *> logs\dashboard.log`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskPath "\SignalHarvester\" -TaskName "Dashboard" -Action $action -Trigger $trigger -Settings $settings
```

```powershell
Start-ScheduledTask -TaskPath "\SignalHarvester\" -TaskName "Dashboard"
```

After changing Python code or the profile, stop and start the task.

## 3. Set up Tailscale

1. **PC:** install Tailscale from https://tailscale.com/download if it isn't
   already installed, and sign in.
2. **Phone:** install the Tailscale app and sign in with the same account.
3. **Admin console** (https://login.tailscale.com/admin/dns): turn on
   **MagicDNS** and **HTTPS Certificates**. A certificate records the PC's
   Tailscale name in public certificate logs, so rename the machine first if its
   name says something you'd rather not publish.
4. **PC:** serve the dashboard to your own devices:

```powershell
tailscale serve --bg 8001
```

```powershell
tailscale serve status
```

`serve status` prints the address, `https://<pc-name>.<tailnet>.ts.net`.

Never use `tailscale funnel` for this: funnel publishes to the whole internet,
and the reader has article text and no login.

To stop serving:

```powershell
tailscale serve reset
```

## 4. On the phone

Open the `https://…ts.net` address once with Tailscale on, then use **Add to Home
Screen**.

**When the PC is off or asleep**, opening the reader shows "Your PC can't be
reached" for a moment and moves to the public demo. This works after the reader
has loaded once on that phone. The demo has no article text or library links.

**Library links** open the library's own page; you sign in there. Keep the card
number in your phone's password manager.

## Troubleshooting

- **502 from the ts.net address:** the dashboard isn't running. Start the task
  and read `logs\dashboard.log`.
- **Pages load partly or hang:** an ad blocker that filters local traffic (such
  as AdGuard for Windows) can stall large responses. Exclude `python.exe` in it.
- **No "Read here" button:** the reader view needs a free outlet and text from
  the last `retention.raw_data_days` (7) days.
