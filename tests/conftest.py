"""The test client speaks plain HTTP, which a server with DEBUG off sends to HTTPS."""
import os

os.environ['HTTPS_ONLY'] = 'False'
