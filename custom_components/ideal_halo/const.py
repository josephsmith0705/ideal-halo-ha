"""Constants for the Ideal Halo integration."""

DOMAIN = "ideal_halo"

CONF_REFRESH_TOKEN = "refresh_token"
# Live updates arrive over the WebSocket; polling only reconciles anything missed.
SCAN_INTERVAL_MINUTES = 5
DEFAULT_BOOST_MINUTES = 60
DEFAULT_HEATING_BOOST_TEMPERATURE = 21.0

ATTR_DURATION = "duration"  # minutes
SERVICE_BOOST_HEATING = "boost_heating"
SERVICE_BOOST_HOT_WATER = "boost_hot_water"

# Cognito details taken from the Halo app's login traffic (pool id from the JWT "iss" claim).
COGNITO_REGION = "eu-west-2"
COGNITO_USER_POOL_ID = "eu-west-2_1dcwwvFIY"
COGNITO_CLIENT_ID = "7j18s897gi761tj4dcv3f3atnp"
COGNITO_ENDPOINT = f"https://cognito-idp.{COGNITO_REGION}.amazonaws.com/"

API_BASE_URL = "https://api.idealhalo.co.uk/halo"
WS_URL = "wss://ws.idealhalo.co.uk/"
# Sent in every WebSocket frame's "meta", copied from the official app.
APP_VERSION = "2.1.0.19127"
