"""
Standalone script to authenticate with YouTube.
Run this interactively before running the archiver for the first time,
or to refresh credentials.
"""

import sys
from pathlib import Path

# Allow importing from the project root
sys.path.insert(0, str(Path(__file__).parent.parent))

from youtube_upload import YouTubeUploader


def main():
    print("=" * 60)
    print("  YouTube Authentication — Lemonade Stand Archiver")
    print("=" * 60)
    print()
    print("This will open a browser window for you to sign in to Google.")
    print("After signing in, credentials will be saved for future use.")
    print()

    uploader = YouTubeUploader()

    print("Starting authentication...")
    if uploader.authenticate():
        print()
        print("=" * 60)
        print("Authentication successful!")
        print("Credentials saved. The archiver is ready to upload.")
        print("=" * 60)
        return 0
    else:
        print()
        print("=" * 60)
        print("Authentication failed.")
        print("=" * 60)
        return 1


if __name__ == "__main__":
    sys.exit(main())
