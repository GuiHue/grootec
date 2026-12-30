# motor turns per degree at the output: gear 50 / 360. Negative = reverse the direction.
SCALE = 0.138888888888889
# position loop in LinuxCNC (the lcec driver only knows velocity commands): 1/s, conservative start value
P = 10
FF1 = 1
# deg/s, 250 rpm motor = 30 deg/s
MAX_OUTPUT = 45

[EMC]
MACHINE = AX5000_BENCH
DEBUG = 0
VERSION = 1.1

[DISPLAY]
DISPLAY = axis
CYCLE_TIME = 0.100
POSITION_OFFSET = RELATIVE
POSITION_FEEDBACK = ACTUAL
GEOMETRY = A
MAX_FEED_OVERRIDE = 1.0
DEFAULT_ANGULAR_VELOCITY = 5
MIN_ANGULAR_VELOCITY = 0.1
MAX_ANGULAR_VELOCITY = 30
# not used here, but AXIS does not start without it
MAX_LINEAR_VELOCITY = 30
INCREMENTS = 10 1 0.1 0.01
PROGRAM_PREFIX = .
# must be set: the default file of AXIS uses X, Y and Z
OPEN_FILE = ./test.ngc

[RS274NGC]
PARAMETER_FILE = bench.var
RS274NGC_STARTUP_CODE = G17 G21 G40 G49 G54 G80 G90 G94

[EMCMOT]
EMCMOT = motmod
COMM_TIMEOUT = 1.0
SERVO_PERIOD = 1000000

[TASK]
TASK = milltask
CYCLE_TIME = 0.010

[HAL]
HALUI = halui
HALFILE = bench.hal

[EMCIO]
EMCIO = io
CYCLE_TIME = 0.100
TOOL_TABLE = bench.tbl

[KINS]
JOINTS = 1
KINEMATICS = trivkins coordinates=A

[TRAJ]
COORDINATES = A
LINEAR_UNITS = mm
ANGULAR_UNITS = degree
DEFAULT_ANGULAR_VELOCITY = 5
MAX_ANGULAR_VELOCITY = 30

[AXIS_A]
MAX_VELOCITY = 30
MAX_ACCELERATION = 100
MIN_LIMIT = -360
MAX_LIMIT = 360

[JOINT_0]
TYPE = ANGULAR
MAX_VELOCITY = 30
MAX_ACCELERATION = 100
MIN_LIMIT = -360
MAX_LIMIT = 360
# A wrong direction or commutation must trip early.
FERROR = 3
MIN_FERROR = 1
# No home switch on the bench: "Home" takes the present position as 0, nothing moves.
HOME = 0
HOME_OFFSET = 0
HOME_SEARCH_VEL = 0
HOME_LATCH_VEL = 0
HOME_SEQUENCE = 0
