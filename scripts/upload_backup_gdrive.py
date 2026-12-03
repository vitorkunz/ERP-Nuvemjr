"""Upload Odoo backup artifacts to a Google Drive Shared Drive folder and prune old backups."""

import argparse
from datetime import datetime, timedelta, timezone
import mimetypes
import os
import sys

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/drive"]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Upload backup files to Google Drive Shared Drive and enforce retention."
    )
    parser.add_argument("--sa-json", required=True, help="Path to Service Account JSON key file.")
    parser.add_argument("--folder-id", required=True, help="Target Google Drive folder ID.")
    parser.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="Delete nuvemjr-backup-* files older than N days (default: 30).",
    )
    parser.add_argument("files", nargs="+", help="Backup file paths to upload.")
    return parser.parse_args()


def build_drive_service(sa_json_path):
    creds = service_account.Credentials.from_service_account_file(sa_json_path, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def upload_file(service, file_path, folder_id):
    filename = os.path.basename(file_path)
    mime_type, _ = mimetypes.guess_type(file_path)
    media = MediaFileUpload(
        file_path,
        mimetype=mime_type or "application/octet-stream",
        resumable=True,
    )
    metadata = {"name": filename, "parents": [folder_id]}
    created = (
        service.files()
        .create(
            body=metadata,
            media_body=media,
            fields="id, name, webViewLink, size",
            supportsAllDrives=True,
        )
        .execute()
    )
    print(f"[GDRIVE OK] {created['name']} (id={created['id']}, size={created.get('size', '?')})")


def prune_old_backups(service, folder_id, retention_days):
    if retention_days <= 0:
        return
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    query = (
        f"'{folder_id}' in parents and trashed = false "
        "and name contains 'nuvemjr-backup-'"
    )
    page_token = None
    while True:
        resp = (
            service.files()
            .list(
                q=query,
                fields="nextPageToken, files(id, name, createdTime)",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                pageToken=page_token,
            )
            .execute()
        )
        for item in resp.get("files", []):
            name = item.get("name", "")
            if not name.startswith("nuvemjr-backup-"):
                continue
            created_raw = item.get("createdTime")
            if not created_raw:
                continue
            created_dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            if created_dt < cutoff:
                service.files().delete(fileId=item["id"], supportsAllDrives=True).execute()
                print(f"[GDRIVE PRUNED] {name} (created={created_raw})")

        page_token = resp.get("nextPageToken")
        if not page_token:
            break


def main():
    args = parse_args()
    if not os.path.isfile(args.sa_json):
        print(f"Service account JSON not found: {args.sa_json}", file=sys.stderr)
        return 1

    missing = [path for path in args.files if not os.path.isfile(path)]
    if missing:
        print(f"Backup file(s) not found: {', '.join(missing)}", file=sys.stderr)
        return 1

    service = build_drive_service(args.sa_json)
    for file_path in args.files:
        upload_file(service, file_path, args.folder_id)

    prune_old_backups(service, args.folder_id, args.retention_days)
    return 0


if __name__ == "__main__":
    sys.exit(main())
