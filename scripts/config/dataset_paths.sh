# Shared dataset locations for the evaluation scripts, independent of model settings.
# Edit defaults here or override DATA_ROOT / individual *_ROOT variables in the environment.
# Individual dataset roots take precedence over DATA_ROOT.

DATA_ROOT="${DATA_ROOT:-./datasets}"

LVBENCH_ROOT="${LVBENCH_ROOT:-${DATA_ROOT}/LVBench}"
LONGVIDEOBENCH_ROOT="${LONGVIDEOBENCH_ROOT:-${DATA_ROOT}/LongVideoBench}"
EGOSCHEMA_ROOT="${EGOSCHEMA_ROOT:-${DATA_ROOT}/egoschema}"
MLVU_ROOT="${MLVU_ROOT:-${DATA_ROOT}/MLVU_Dev/MLVU}"
VIDEOMME_ROOT="${VIDEOMME_ROOT:-${DATA_ROOT}/Video-MME}"
VIDEO_HOLMES_ROOT="${VIDEO_HOLMES_ROOT:-${DATA_ROOT}/Video-Holmes}"
