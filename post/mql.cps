// ===================================================================================================
//  groot MQL block for a Fusion post processor (Autodesk "LinuxCNC" post and other posts with the
//  same coolant functions). Paste it at the very END of your copy of the .cps file.
//
//  JavaScript uses the last definition of a function, so this replaces the post's coolant functions
//  and nothing in the rest of the file has to be edited.
//
//    coolant of the tool in Fusion     output
//    Flood, Mist, Flood and mist       M88 P<volume>    air and fluid
//    Air                               M88 P0           air only
//    Disabled                          M89              off
//
//  The volume comes from the operation (property "MQL volume"); 0 there means: use the post's default.
//  Operation properties only show up in Fusion when the setup has a machine definition that uses this post.
//  M88 and M89 are described in docs/MQL.md of the grootec repository.
// ===================================================================================================

properties.mqlDefaultVolume = {
  title      : "MQL default volume",
  description: "Volume for M88 P when the operation does not set its own.",
  type       : "number",
  value      : 50,
  scope      : "post"
};
properties.mqlVolume = {
  title      : "MQL volume",
  description: "Volume for M88 P in this operation. 0 = default volume of the post.",
  type       : "number",
  value      : 0,
  scope      : "operation"
};

var MQL_MAX_VOLUME = 175; // [MQL]VOLUME_MAX in grootec.ini
var mqlVolumeFormat = createFormat({prefix:"P", decimals:1});
var mqlLastCode = "M89";

function getMqlVolume() {
  var volume = 0;
  if (typeof currentSection != "undefined" && currentSection) {
    volume = Number(getProperty("mqlVolume", currentSection.getId()));
  }
  if (!(volume > 0)) {
    volume = Number(getProperty("mqlDefaultVolume"));
  }
  if (!(volume > 0) || volume > MQL_MAX_VOLUME) {
    error(localize("MQL volume must be above 0 and at most ") + MQL_MAX_VOLUME + ".");
  }
  return volume;
}

function getCoolantCodes(coolant) {
  var code;
  if (typeof isProbeOperation == "function" && isProbeOperation()) {
    coolant = COOLANT_OFF;
  }
  switch (coolant) {
  case COOLANT_FLOOD:
  case COOLANT_MIST:
  case COOLANT_FLOOD_MIST:
    code = "M88 " + mqlVolumeFormat.format(getMqlVolume());
    break;
  case COOLANT_AIR:
    code = "M88 P0";
    break;
  case COOLANT_OFF:
    code = "M89";
    break;
  default:
    onUnsupportedCoolant(coolant);
    code = "M89";
  }
  var force = typeof forceCoolant != "undefined" && forceCoolant;
  if (typeof forceCoolant != "undefined") {
    forceCoolant = false;
  }
  if (typeof currentCoolantMode != "undefined") {
    currentCoolantMode = coolant; // other parts of the post may look at it
  }
  if (code == mqlLastCode && !force) {
    return undefined; // already active
  }
  mqlLastCode = code;
  return [code];
}

// always a block of its own: M88 and M89 are remapped and must not share a line with another remap or M6
function setCoolant(coolant) {
  var codes = getCoolantCodes(coolant);
  if (codes) {
    writeBlock(codes[0]);
  }
  return undefined;
}
