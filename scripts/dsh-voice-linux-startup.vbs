Set shell = CreateObject("WScript.Shell")
command = "wsl.exe -d Ubuntu-24.04 --user dsh -- bash -lc ""cd /home/dsh/dsh-voice && bash scripts/run-linux-stack.sh"""
shell.Run command, 0, False
