"""Rconsole's own OAuth app IDs, shared by every install.

Fill these in once (see docs/storage-services.md) and nobody who uses Rconsole has to create anything: they tap
Connect and approve. These are public "device" / PKCE clients, so shipping them is how they are meant to be used.
An environment variable of the same name without ``DEFAULT_`` overrides each one.
"""
DEFAULT_GOOGLE_CLIENT_ID = ""          # OAuth client of type "TVs and Limited Input devices"
DEFAULT_GOOGLE_CLIENT_SECRET = ""
DEFAULT_ONEDRIVE_CLIENT_ID = ""        # with "Allow public client flows" on
DEFAULT_DROPBOX_APP_KEY = ""
