import argparse

import desktop_jarvis
from overlay import Overlay, Session, run_session


def launch():
    parser = argparse.ArgumentParser(description="Desktop Jarvis Skydive Overlay")
    parser.add_argument("--live-screen", action="store_true", default=True, help="Continuously stream screen frames (default on)")
    parser.add_argument("--no-live-screen", action="store_false", dest="live_screen", help="Disable continuous screen streaming")
    parser.add_argument("--fps", type=float, default=0.5, help="Screen stream rate in FPS")
    parser.add_argument("--model", type=str, default=desktop_jarvis.MODEL, help="Gemini Live model name")
    parser.add_argument("--replies", action="store_true", help="Start with spoken replies unmuted")
    args = parser.parse_args()
    ui = Overlay(args, Session, run_session)
    ui.start()
    ui.run()


if __name__ == "__main__":
    launch()
