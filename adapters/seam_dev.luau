--!strict

local Types = require("./types")

-- Seam dev, checked out as the vendor/seam-dev submodule.
-- https://github.com/MiaGobble/Seam/tree/dev
--
-- assemble.py copies the submodule's `src` to `@seam_dev` and injects headless `game` / `task`.
-- Dev reads and writes state through `.Value`, where experimental has `Get` and `Set`.

type Computed = Types.Computed
type Signal = Types.Signal
type Framework = Types.Framework

local Seam = require("@seam_dev") :: any

-- Begin and End skip the table.pack that calling Seam.Batch(fn) does.
local BeginBatch: () -> () = Seam.Batch.Begin
local EndBatch: () -> () = Seam.Batch.End

local scope: any = nil
local currentUse: ((any) -> any)? = nil

-- The scope's constructors, read once per build. Indexing a scope goes through its __index metamethod.
local scopeValue: any = nil
local scopeComputed: any = nil
local scopeEffect: any = nil

local function getScope(): any
	local s = scope

	if not s then
		s = Seam.Scope(Seam)
		scope = s
		scopeValue = s.Value
		scopeComputed = s.Computed
		scopeEffect = s.Effect
	end

	return s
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

-- Inside a callback, read through Use so the read is tracked. Outside one, `.Value`.
local function reader(state: any): () -> any
	return function(): any
		local use = currentUse

		if use then
			return use(state)
		end

		return state.Value
	end
end

local function cleanup()
	currentUse = nil
	local s = scope
	scope = nil
	scopeValue = nil
	scopeComputed = nil
	scopeEffect = nil

	if s then
		s:Destroy()
	end
end

local M: Framework = {
	signal = function(initial: any): Signal
		local s = getScope()
		local state = scopeValue(s, initial)

		return {
			read = reader(state),
			write = function(value: any)
				state.Value = value
			end,
		}
	end,
	computed = function(fn: () -> any): Computed
		local s = getScope()

		return {
			read = reader(scopeComputed(s, tracked(fn))),
		}
	end,
	effect = function(fn: () -> ...any)
		local s = getScope()
		scopeEffect(s, tracked(fn))
	end,
	withBatch = function(fn: () -> ())
		BeginBatch()
		local ok, err: any = pcall(fn)
		EndBatch()

		if not ok then
			error(err, 0)
		end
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
