--!strict

-- Headless stand-ins for the Roblox globals Seam touches while loading and firing signals.
-- Luau gives every module its own environment, so `assemble.py` injects these into the rewritten
-- sources. `task.spawn` resumes immediately, matching Roblox until the first yield, and rethrows
-- so an effect error fails the run instead of only being printed.

local deferred: { { n: number, [number]: any } } = {}

local function resume(fnOrThread: any, ...: any)
	local co = if type(fnOrThread) == "thread" then fnOrThread else coroutine.create(fnOrThread)
	local ok, err: any = coroutine.resume(co, ...)
	if not ok then
		error(err, 0)
	end
end

local function enqueue(fn: any, ...: any)
	table.insert(deferred, table.pack(fn, ...))
end

local function flush()
	while deferred[1] ~= nil do
		local pending = deferred
		deferred = {}
		for _, packed in pending do
			resume(packed[1], table.unpack(packed, 2, packed.n))
		end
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

local runService = {
	IsClient = function(): boolean
		return false
	end,
	IsServer = function(): boolean
		return true
	end,
	Heartbeat = event(),
	RenderStepped = event(),
	PreRender = event(),
}

local game = {
	GetService = function(_self: any, name: string): any
		if name == "RunService" then
			return runService
		end
		error(`headless game has no service {name}`, 0)
	end,
	IsLoaded = function(): boolean
		return true
	end,
}

local task = {
	spawn = resume,
	defer = enqueue,
	delay = function(_seconds: number, fn: any, ...: any)
		enqueue(fn, ...)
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
	flush = flush,
}
