#!/usr/bin/env python3
"""Run the RSS regression suite as an explicit pipeline operation."""
import subprocess
import sys

if __name__ == '__main__':
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], check=True)
