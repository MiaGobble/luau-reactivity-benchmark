--!strict

local Types = require("./types")
local env = require("./support/seam_env")

-- Seam 1.1.0, the published Wally package: miagobble/seam@1.1.0
-- https://github.com/MiaGobble/Seam/tree/v1.1.0
--
-- The package root waits on RunService, so this adapter requires Value, Computed, and Batch
-- directly. assemble.py injects headless `game` / `task` into the installed sources.
-- 1.1.0 has no effect primitive. An effect is a Computed, pulled once on create so its
-- Changed subscriptions exist before effect() returns. Later runs come from those signals.

type Computed = Types.Computed
type Signal = Types.Signal
type Framework = Types.Framework

local flushDeferred = env.flush
local Batch = require("@seam11/Modules/Batch") :: any
local Value = require("@seam11/Constructors/States/Value") :: (any) -> any
local createComputed = require("@seam11/Constructors/States/Computed") :: ((any) -> any) -> any

-- Scope's metadata loader requires every constructor, including ones that touch DataModel
-- services at load. Own the states we create and Destroy them on cleanup instead.
local owned: { any }? = nil
local tracking: ((any) -> any)? = nil
local batchDepth = 0

local function track(node: any): any
	local list = owned
	if not list then
		list = {}
		owned = list
	end
	table.insert(list, node)
	return node
end

local function cleanup()
	tracking = nil
	batchDepth = 0
	flushDeferred()
	local list = owned
	owned = nil
	if not list then
		return
	end
	for index = #list, 1, -1 do
		list[index]:Destroy()
	end
end

-- `read` has no Use argument, so forward the Use that Computed passed into the active callback.
local function tracked(fn: () -> any): (any) -> any
	return function(use: any): any
		local previous = tracking
		tracking = use
		local result = fn()
		tracking = previous
		return result
	end
end

local function readNode(node: any): any
	local use = tracking
	if use then
		return use(node)
	end
	return node.Value
end

local function runBatch(fn: () -> ())
	Batch(fn)
end

local M: Framework = {
	signal = function(initial: any): Signal
		local node = track(Value(initial))
		return {
			read = function(): any
				return readNode(node)
			end,
			write = function(value: any)
				node.Value = value
			end,
		}
	end,
	computed = function(fn: () -> any): Computed
		local node = track(createComputed(tracked(fn)))
		return {
			read = function(): any
				return readNode(node)
			end,
		}
	end,
	-- Subscriptions are created during the first evaluation, so read .Value once before returning.
	effect = function(fn: () -> ...any)
		local node = track(createComputed(tracked(function(): any
			fn()
			return nil
		end)))
		local _ = node.Value
	end,
	withBatch = function(fn: () -> ())
		batchDepth += 1
		local ok, err: any = pcall(runBatch, fn)
		batchDepth -= 1
		if batchDepth == 0 then
			flushDeferred()
		end
		if not ok then
			tracking = nil
			error(err, 0)
		end
	end,
	withBuild = function<T>(fn: () -> T): T
		if owned then
			cleanup()
		end
		owned = {}
		tracking = nil
		batchDepth = 0
		local ok, result: any = pcall(fn)
		flushDeferred()
		if not ok then
			cleanup()
			error(result, 0)
		end
		return result
	end,
	cleanup = cleanup,
}

return M
