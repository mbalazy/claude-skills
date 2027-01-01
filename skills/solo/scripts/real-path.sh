# Sourced. real_path <path> - absolute, links resolved, also for a file that does not exist; "" stays "".
# A marker and an event outlive the directory they were written from, and shift_counts.py compares
# paths made by the same call.
real_path() {
  [ -z "$1" ] || python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"
}
