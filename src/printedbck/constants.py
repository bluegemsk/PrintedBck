"""Format constants of the PrintedBck v1 sheet format."""

MAGIC = b"PBCK"
FORMAT_VERSION = 1
PROJECT_URL = "https://github.com/bluegemsk/PrintedBck"

DEFAULT_KDF_ITERATIONS = 600_000
FLAG_ENCRYPTED = 0x01

COMPRESSION_IDS = {"none": 0, "zstd": 1, "bzip2": 2}
COMPRESSION_NAMES = {v: k for k, v in COMPRESSION_IDS.items()}

PROFILE_IDS = {"custom": 0, "reliable": 1, "high-density": 2}
PROFILE_NAMES = {v: k for k, v in PROFILE_IDS.items()}

# Labels for the deterministic SHA-256 based scrambling streams.  They are part
# of the format: changing them breaks compatibility with printed sheets.
SEED_DATA_PERM = b"PrintedBck/v1/data/perm/"
SEED_DATA_WHITE = b"PrintedBck/v1/data/white/"
SEED_HDR_PERM = b"PrintedBck/v1/header/perm"
SEED_HDR_WHITE = b"PrintedBck/v1/header/white/"
