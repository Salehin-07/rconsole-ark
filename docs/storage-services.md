# Other storage services

Files (`RCONSOLE_STORAGE`) and backups (`RCONSOLE_BACKUP_TO`) can also use `cloud` (Google Drive, Dropbox,
OneDrive), `s3`, `webdav` or `folder`. Everything is set on the dashboard's **Repo storage** page.

## Google Drive, Dropbox, OneDrive

Tap **Connect**. Google and OneDrive show a short code to enter on their page; Dropbox shows a code to paste back.
Then choose *Other* under **Where your files live**. If your host wipes its disk, tap **Show as environment
variable** and add that one line to the host.

### Once, for the owner of this Rconsole

If no app IDs are built in, the page shows boxes for them. Create them once:

* **Google:** [Cloud Console](https://console.cloud.google.com/apis/credentials): enable the Drive API, publish the
  consent screen, create a client of type *TVs and Limited Input devices*. Only files Rconsole creates are visible
  to it (`drive.file`).
* **OneDrive:** [Entra](https://entra.microsoft.com): register an app and turn on *Allow public client flows*.
* **Dropbox:** [App console](https://www.dropbox.com/developers/apps): scoped app, file read and write, copy the App key.

To spare every user this step, put the IDs in `cloudapps.py`.

## S3-compatible and WebDAV

Fill in the boxes (endpoint, bucket and keys, or address, user and password), tap Save, then Test.

## Folder

`RCONSOLE_STORE_DIR=/mnt/disk/rconsole`.

## Switching

Placeholders are brought back from the old place first, then everything is uploaded to the new one. The old copy is
not deleted.
