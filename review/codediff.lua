-- Isolated, foreground reviewer. Inputs are anonymous snapshots, never real files.
local env, api = vim.env, vim.api
local function review()
  vim.opt.runtimepath:prepend(env.JARVIS_CODEDIFF)
  vim.opt.termguicolors = true
  vim.cmd("colorscheme default")
  vim.cmd("runtime plugin/codediff.lua")
  require("codediff.core.diff") -- fail closed if the native library isn't installed
  local cd = require("codediff")
  cd.setup({
    highlights = {
      line_insert = "#173729", line_delete = "#40232b",
      char_insert = "#24553c", char_delete = "#693340",
    },
    diff = {
      layout = "side-by-side",
      filler_text = "", ignore_trim_whitespace = false, gutter_signs = true,
    },
    keymaps = { view = {
      quit = false, toggle_stage = false, stage_hunk = false, unstage_hunk = false,
      discard_hunk = false, diff_get = false, diff_put = false, open_in_prev_tab = false,
    }},
  })
  local left, right, unified = unpack(vim.split(env.JARVIS_REVIEW_INPUTS, " "))
  vim.cmd("edit " .. unified)
  local raw = api.nvim_get_current_buf()
  vim.bo[raw].filetype = "diff"
  vim.wo.statusline = "  UNIFIED DIFF  %l/%L"
  vim.cmd("CodeDiff file " .. left .. " " .. right)
  vim.wait(2500, function() return cd.get_session() ~= nil end, 10)
  local session = assert(cd.get_session(), "No CodeDiff session")
  local ft = vim.filetype.match({filename = env.JARVIS_REVIEW_PATH})
  local function style()
    local s = cd.get_session(session.tabpage)
    if not s then return end
    for _, side in ipairs({"original", "modified"}) do
      local item = s[side]
      local buf, win = item.bufnr, item.winid
      if buf and api.nvim_buf_is_valid(buf) and buf ~= raw then
        if ft and vim.bo[buf].filetype ~= ft then vim.bo[buf].filetype = ft end
        vim.bo[buf].readonly, vim.bo[buf].modifiable = true, false
      end
      if win and api.nvim_win_is_valid(win) then
        local label = s.layout == "inline" and "CHANGES" or (side == "original" and "BEFORE" or "PROPOSED")
        vim.wo[win].statusline = "  " .. label .. "   %l/%L"
        vim.wo[win].number = true
      end
    end
  end
  style()
  api.nvim_create_autocmd("WinEnter", {callback = function() vim.schedule(style) end})
  vim.o.showtabline = 2
  vim.o.tabline = "  %{$JARVIS_REVIEW_PATH} %= t: layout   gt: unified   q: return   Q: reject  "
  if vim.o.columns < 125 then vim.cmd("tabfirst") end
  vim.keymap.set("n", "q", function()
    vim.fn.writefile({"reviewed"}, env.JARVIS_REVIEW_DONE)
    vim.cmd("qa!")
  end)
  vim.keymap.set("n", "Q", "<cmd>cq<CR>")
end

local ok, err = pcall(review)
if not ok then
  io.stderr:write("Cannot start CodeDiff: " .. tostring(err) .. "\n")
  vim.cmd("cq")
end
