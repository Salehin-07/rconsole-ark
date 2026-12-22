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

## Google Drive and everything else (rclone)

1. On your own computer install [rclone](https://rclone.org/install/) and run `rclone config` to create a remote
   (for example `gdrive`, type *drive*).
2. Copy its section from the file shown by `rclone config file`, including the `[gdrive]` line.
3. Set `RCONSOLE_RCLONE_CONFIG` to that text, or to its base64 form if your host only takes one line
   (`base64 -w0 section.conf`), and `RCONSOLE_RCLONE_REMOTE=gdrive:rconsole`.

Rconsole downloads rclone on first use and verifies its checksum. rclone needs memory of its own, so on very small
instances S3 is the lighter choice. SFTP keys must be given inline (`key_pem`), not as a file path.

## Folder

`RCONSOLE_STORE_DIR=/mnt/disk/rconsole`.

## Switching

Placeholders are brought back from the old place before the new one is used, and everything is then uploaded to the
new one. The old copy is not deleted. In a cluster, sharing the head's backup with members works only with a git repo.
