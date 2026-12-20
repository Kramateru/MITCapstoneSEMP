"""
Canonical default credentials for local and seeded environments.
"""

import os

ADMIN_EMAIL = "admin@stpetervelle.edu.ph"
ADMIN_PASSWORD = "SPVAdmin2026"

TRAINER_EMAIL = "trainer@stpetervelle.edu.ph"
TRAINER_PASSWORD = "SPVTrainer2026"

TRAINEE_EMAIL = "mcureta@fatima.edu.ph"
TRAINEE_FULL_NAME = "Maria Cureta"
TRAINEE_PASSWORD = "SPVTrainee2026"

# Demo mode (DEMO_MODE=1) uses fictional accounts only, so a demo database never holds real people.
if os.getenv("DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on"}:
    ADMIN_EMAIL, ADMIN_PASSWORD = "admin@spv-demo.edu.ph", "DemoAdmin2026"
    TRAINER_EMAIL, TRAINER_PASSWORD = "trainer@spv-demo.edu.ph", "DemoTrainer2026"
    TRAINEE_EMAIL, TRAINEE_FULL_NAME, TRAINEE_PASSWORD = "trainee@spv-demo.edu.ph", "Jamie Dela Cruz", "DemoTrainee2026"

DEFAULT_TRAINEE_PASSWORD = TRAINEE_PASSWORD

SAMPLE_TRAINEE_ACCOUNTS = (
    {
        "email": "sample.trainee1@stpetervelle.edu.ph",
        "full_name": "Alyssa Ramos",
    },
    {
        "email": "sample.trainee2@stpetervelle.edu.ph",
        "full_name": "Noah Santos",
    },
)
