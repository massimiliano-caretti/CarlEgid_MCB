"""
The "fitness" domain agent: strength training and bodybuilding coach (engine/domains/everyday/fitness, the tools in
engine/domains/everyday/fitness/tools/).

Programmes (periodisation, weekly sets per muscle, RPE / RIR, deloads), the exercise library, training logs with
estimated 1RM, PRs, volume and charts, nutrition targets, body fat, powerlifting points, workload ratio (the Garmin
store when present), workout app imports and technique from video (MediaPipe Pose, optional). Every number is
computed by code. Owner only; training and body data stay on this computer (the chat is marked as holding health
data). The quick calculator (fitness_calc) stays in the main loop as a keyword-only tool.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PYTHON, Dependency, OnlineService
from engine.domains.everyday.fitness.exercises import DEFAULT_FREE_DB, DEFAULT_WGER
from engine.domains.everyday.cooking.tools import FoodNutritionTool
from engine.domains.everyday.fitness.tools import (FitnessCalcTool, FitnessEnduranceTool, FitnessExercisesTool, FitnessFoodTool,
                                        FitnessLogTool, FitnessProgrammeTool, FitnessReadExportTool,
                                        FitnessReadinessTool, FitnessTechniqueTool)

OPEN_FOOD_FACTS = OnlineService(
    "openfoodfacts", "Open Food Facts (public food database, online)",
    "nutrition facts of packaged foods by barcode", consent=False,
    note="Community data under the ODbL licence: only the barcode is sent.")

AGENT_PIP = "python -m pip install {name}   (in the agent's Python environment, agent.python_executable)"
FREE_DB_DIR = DEFAULT_FREE_DB.rsplit("/dist/", 1)[0]
WGER_URL = "https://wger.de/api/v2/exerciseinfo/?limit=1000"

AGENT = load_agent(
    Path(__file__).with_name("fitness.md"),
    agent_tools=(FitnessCalcTool, FitnessExercisesTool, FitnessProgrammeTool, FitnessReadExportTool, FitnessLogTool,
                 FitnessTechniqueTool, FitnessFoodTool, FoodNutritionTool, FitnessEnduranceTool,
                 FitnessReadinessTool),
    dependencies=(
        Dependency("opencv", "OpenCV (Python)", PYTHON, "cv2", "reads the frames of technique videos", "Apache-2.0",
                   {"any": AGENT_PIP.format(name="opencv-python")}, url="https://opencv.org"),
        Dependency("mediapipe", "MediaPipe Pose (Python)", PYTHON, "mediapipe",
                   "body landmarks for the technique check and repetition counting (offline)", "Apache-2.0",
                   {"any": AGENT_PIP.format(name="mediapipe")},
                   url="https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker"),
        Dependency("openpyxl", "openpyxl", ENGINE, "openpyxl", "programmes as Excel workbooks", "MIT",
                   {"any": "python -m pip install openpyxl   (in CarlEgid's engine environment)"}),
        Dependency("free_exercise_db", "free-exercise-db data", PATH, DEFAULT_FREE_DB,
                   "~800 more exercises with instructions (offline)", "Unlicense (public domain)",
                   {"linux": f"git clone https://github.com/yuhonas/free-exercise-db {FREE_DB_DIR}",
                    "macos": f"git clone https://github.com/yuhonas/free-exercise-db {FREE_DB_DIR}",
                    "windows": "git clone https://github.com/yuhonas/free-exercise-db "
                               "$HOME\\.local\\share\\carlegid\\fitness\\free-exercise-db"},
                   url="https://github.com/yuhonas/free-exercise-db"),
        Dependency("wger_data", "wger exercise data", PATH, DEFAULT_WGER,
                   "multilingual exercise names and muscles (offline copy)", "CC-BY-SA 4.0",
                   {"linux": f"mkdir -p {DEFAULT_WGER.rsplit('/', 1)[0]} && curl -L -o {DEFAULT_WGER} '{WGER_URL}'",
                    "macos": f"mkdir -p {DEFAULT_WGER.rsplit('/', 1)[0]} && curl -L -o {DEFAULT_WGER} '{WGER_URL}'",
                    "windows": "New-Item -ItemType Directory -Force $HOME\\.local\\share\\carlegid\\fitness\\wger; "
                               f"Invoke-WebRequest '{WGER_URL}' -OutFile "
                               "$HOME\\.local\\share\\carlegid\\fitness\\wger\\exerciseinfo.json"},
                   url="https://wger.de"),
    ),
    online=(OPEN_FOOD_FACTS,),
)
