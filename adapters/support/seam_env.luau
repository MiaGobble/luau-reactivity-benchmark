--!strict

-- Headless stand-ins for the Roblox globals Seam touches while loading and firing signals.
-- Luau gives every module its own environment, so `assemble.py` injects these into the rewritten
-- sources. `task.spawn` resumes immediately, matching Roblox until the first yield, and rethrows
-- so an effect error fails the run instead of only being printed. Seam never defers, so `defer`
-- and `delay` resume immediately too.

local function resume(fnOrThread: any, ...: any)
	local co = if type(fnOrThread) == "thread" then fnOrThread else coroutine.create(fnOrThread)
	local ok, err: any = coroutine.resume(co, ...)
	if not ok then
		error(err, 0)
	end
end

local function event(): any
	return {
		Connect = function(): any
			return {
				Connected = true,
				Disconnect = function() end,
			}
		end,
	}
end

-- The package root requires every constructor, and Lifetime, StyleSheet, and Tween fetch their
-- service at load. The benchmark never calls those constructors, so empty tables are enough.
local services: { [string]: any } = {
	RunService = {
		IsClient = function(): boolean
			return false
		end,
		IsServer = function(): boolean
			return true
		end,
		Heartbeat = event(),
		RenderStepped = event(),
		PreRender = event(),
	},
	Debris = {},
	CollectionService = {},
	TweenService = {},
}

local game = {
	GetService = function(_self: any, name: string): any
		local service = services[name]
		if service == nil then
			error(`headless game has no service {name}`, 0)
		end
		return service
	end,
	IsLoaded = function(): boolean
		return true
	end,
}

local task = {
	spawn = resume,
	defer = resume,
	delay = function(_seconds: number, fn: any, ...: any)
		resume(fn, ...)
	end,
	cancel = function(co: any)
		if type(co) == "thread" and coroutine.status(co) ~= "dead" then
			coroutine.close(co)
		end
	end,
}

return {
	game = game,
	task = task,
}
