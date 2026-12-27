---
name: pc-health-check
description: Check why the PC is slow or how it is doing - CPU, memory, disk space, heavy programs, internet speed.
---

1. Call `get_system_status` for CPU, memory and disk.
2. Call `run_powershell` with: Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 5 Name, @{N='MB';E={[math]::Round($_.WorkingSet64/1MB)}}
   (it is read-only, so it runs without asking).
3. If they mentioned the internet, a video buffering or a download, call `internet_speed_test`.
4. Say what stands out in plain words: memory above 85 percent, the C drive under 20 GB free, one program using far more than the rest, download speed under 5 Mbps.
5. The program called python is YOU (your voice and face run in it) - never offer to close it; just say it is you.
6. Suggest one concrete fix and ask before doing it. Closing a program is `close_application`. Never end a process they did not agree to.
