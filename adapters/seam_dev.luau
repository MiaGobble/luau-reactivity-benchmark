--!strict

local createSeamAdapter = require("./support/create_seam_adapter")

-- Seam 2.1, the dev branch checked out as the vendor/seam-dev submodule, with DeferUpdates left off.
-- https://github.com/MiaGobble/Seam/tree/dev

return createSeamAdapter(require("@seam_dev") :: any)
