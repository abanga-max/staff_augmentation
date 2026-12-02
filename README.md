# Staff Augmentation

## Daily loop

1. **Pull the latest changes** before starting any new task:
   ```bash
   git checkout main && git pull
   ```
2. **Branch out** and commit small changes often:
   ```bash
   git checkout -b feature/your-task
   git add -A
   git commit -m "Short summary of the change"
   ```
3. **Open a Pull Request (PR)** when a feature works. Push it, open a PR on GitHub, have one teammate review the code and click Merge:
   ```bash
   git push -u origin feature/your-task
   ```
4. **Sync briefly.** Do a quick 5-minute check-in (in person or on Discord/Slack) whenever someone merges big changes or gets stuck.
