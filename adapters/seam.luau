--!strict

local Types = require("./types")

-- Seam experimental, checked out as the vendor/seam submodule.
-- https://github.com/MiaGobble/Seam/tree/experimental
--
-- assemble.py copies the submodule's `src` to `@seam` and injects headless `game` / `task`.

type Computed = Types.Computed
type Signal = Types.Signal
type Framework = Types.Framework

local Seam = require("@seam") :: any

local scope: any = nil
local currentUse: ((any) -> any)? = nil

local function getScope(): any
	if not scope then
		scope = Seam.Scope(Seam)
	end
	return scope
end

local function readState(state: any): any
	local use = currentUse
	if use then
		return use(state)
	end
	return state:Get()
end

-- `read` takes no Use argument, so forward the Use that Computed or Effect passed in.
local function tracked(fn: () -> any): (any) -> any
	return function(use: any): any
		local previous = currentUse
		currentUse = use
		local result = fn()
		currentUse = previous
		return result
	end
end

local function cleanup()
	currentUse = nil
	local s = scope
	scope = nil
	if s then
		s:Destroy()
	end
end

local M: Framework = {
	signal = function(initial: any): Signal
		local state = getScope():Value(initial)
		return {
			read = function(): any
				return readState(state)
			end,
			write = function(value: any)
				state:Set(value)
			end,
		}
	end,
	computed = function(fn: () -> any): Computed
		local state = getScope():Computed(tracked(fn))
		return {
			read = function(): any
				return readState(state)
			end,
		}
	end,
	effect = function(fn: () -> ...any)
		getScope():Effect(tracked(fn))
	end,
	withBatch = function(fn: () -> ())
		Seam.Batch(fn)
	end,
	withBuild = function<T>(fn: () -> T): T
		cleanup()
		local ok, result: any = pcall(fn)
		if not ok then
			cleanup()
			error(result, 0)
		end
		return result
	end,
	cleanup = cleanup,
}

return M
