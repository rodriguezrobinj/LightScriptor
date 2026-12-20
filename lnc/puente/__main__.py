"""python -m lnc.puente: el puente en desarrollo, sin el .exe."""
import multiprocessing
import sys

from lnc.puente import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
