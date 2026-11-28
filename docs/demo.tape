# Regenerate with: vhs docs/demo.tape  (from the repo root, with usb-rea installed in .venv)
Output docs/demo.gif
Output docs/demo.mp4
Set FontSize 14
Set Width 1200
Set Height 820
Set Theme "Dracula"
Set TypingSpeed 40ms
Hide
Type `export PATH=$PWD/.venv/bin:$PATH PS1='$ ' && cd $(mktemp -d) && clear` Enter
Show
Type "# a fan controller that only has a Windows app. Its capture: labelled clicks + status polls" Enter
Sleep 800ms
Type "usb-rea demo --device fan -o fan | head -8" Enter
Sleep 5s
Type "# protocol found. Now plug the generated driver into a fan that checks every byte:" Enter
Sleep 800ms
Type "clear; usb-rea demo --device fan -o fan --try | sed -n '/^plugging/,$p'" Enter
Sleep 9s
Type "sed -n '/^## .fan/,/^Evidence/p' fan/report.md | head -12" Enter
Sleep 6s
