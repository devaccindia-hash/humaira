---
name: tidy-a-folder
description: Organise a messy folder such as Downloads or the Desktop into subfolders by type, safely.
---

1. Ask which folder if they did not say. Default to Downloads.
2. Look first: `list_files` on the folder, and tell them roughly what is there (so many pictures, documents, installers...).
3. Propose the plan in one sentence: Pictures, Documents, Videos, Music, Installers, Archives, Other. Nothing is deleted.
4. Only after they say yes, call `run_powershell` with a command that creates those subfolders inside the folder and moves the files by extension with Move-Item. It will ask them to confirm again by voice - that is expected.
5. Move files only. Leave existing subfolders and shortcuts (.lnk) where they are. Never delete anything.
6. Finish by saying how many files went where.
