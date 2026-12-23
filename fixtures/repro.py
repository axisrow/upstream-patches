import sys, os
sys.path.insert(0, os.getcwd())
from calculator import total
if total(3, 5) != 15:
    print("KNOWN_BUG:TOTAL")
    sys.exit(1)
print("PASS:TOTAL")
