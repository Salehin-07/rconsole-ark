# Other storage services

Besides the GitHub repo, files (`RCONSOLE_STORAGE`) and backups (`RCONSOLE_BACKUP_TO`) can use `s3`, `webdav`,
`rclone` or `folder`. Set them in the environment, or on the dashboard's Repo storage page, then check with
`storage test s3` (or the Test button). Encryption still needs `RCONSOLE_BACKUP_PASSPHRASE`.

**On hosts that wipe the disk, set these as environment variables.** Settings saved in the dashboard are on the
disk and are lost with it, so a blank instance would not know where to restore from.

## S3-compatible

```
RCONSOLE_S3_ENDPOINT=https://<account>.r2.cloudflarestorage.com   # leave empty for AWS
RCONSOLE_S3_BUCKET=my-rconsole
RCONSOLE_S3_REGION=auto
RCONSOLE_S3_ACCESS_KEY=...
RCONSOLE_S3_SECRET_KEY=...
RCONSOLE_STORAGE=s3
RCONSOLE_BACKUP_TO=s3
```

## WebDAV

`RCONSOLE_WEBDAV_URL`, `RCONSOLE_WEBDAV_USER`, `RCONSOLE_WEBDAV_PASSWORD`.

## Google Drive and other clouds

Everything is done on the dashboard (**Repo storage, Other storage services, Google Drive and other clouds**), from a
phone or computer. Nothing to install on your device.

* **Dropbox, OneDrive, Box, pCloud, Yandex:** press *Sign in*, allow access, then copy the address of the page that
  fails to load (`http://127.0.0.1:53682/...`) and paste it back.
* **Google Drive:** needs your own free OAuth client, because rclone's shared Google sign-in is being retired.
  In Google Cloud Console enable the Drive API, publish the consent screen, create an OAuth client of type
  *Web application* with the redirect address the dashboard shows, and enter its ID and secret. Rconsole only asks
  for access to files it creates itself (`drive.file`).
* **Mega, SFTP, FTP, Azure Blob:** fill in the form.

Afterwards choose *Other* under **Where your files live**, or pick it under **Backups go to**.
If your host wipes its disk, press **Show as environment variables** and add both lines to the host's environment.

## Folder

`RCONSOLE_STORE_DIR=/mnt/disk/rconsole`.

## Switching

Placeholders are brought back from the old place before the new one is used, and everything is then uploaded to the
new one. The old copy is not deleted. In a cluster, sharing the head's backup with members works only with a git repo.
