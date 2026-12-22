--!strict

local createSeamAdapter = require("./support/create_seam_adapter")

-- Seam 2.0, the published Wally package: miagobble/seam
-- https://github.com/MiaGobble/Seam/tree/v2.0

return createSeamAdapter(require("@seam2") :: any)
