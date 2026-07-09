#!/bin/bash
cd "$(dirname "$0")"
python3 server.py 5178 &
sleep 1
open "http://localhost:5178"
wait
