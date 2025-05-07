# config/settings.py


class Config:
    # API Keys
    WOLFRAM_APP_ID = "REMOVED"
    # GENAI_API_KEY = "REMOVED"
    GEMINI_API_KEY="REMOVED"
    WEATHER_API_KEY = "REMOVED"
    NEWS_API_KEY = "REMOVED"

    # Email Settings
    EMAIL_FROM = "you@example.com"
    EMAIL_PASSWORD = "REMOVED"
    SMTP_SERVER = "smtp.gmail.com"
    SMTP_PORT = 587

    # Email Contact List
    EMAIL_CONTACTS = {
        "Contact": "contact@example.com",
        "Contact": "contact@example.com",
        "Contact": "contact@example.com",
        "Contact": "contact@example.com",
        "Contact": "contact@example.com",
        "Contact": "contact@example.com",
        # Add more contacts as needed
    }

    # File Paths
    MUSIC_DIR = "C:\\Users\\Admin\\Music"

    # Available Functionalities
    FUNCTIONALITIES = [
        "Open Applications",
        "Search the Web",
        "Get Weather Information",
        "Play Music",
        "Stop Music",
        "Check System Status",
        "Set Reminders",
        "Send Email",
        "Get Latest News",
        "Take Screenshot",
    ]
