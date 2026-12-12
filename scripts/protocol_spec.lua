-------------------------------------------------------------------------------
-- This file is part of the 'SLAC Firmware Standard Library'. It is subject to
-- the license terms in the LICENSE.txt file found in the top-level directory
-- of this distribution and at:
--    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
-- No part of the 'SLAC Firmware Standard Library', including this file, may be
-- copied, modified, propagated, or distributed except according to the terms
-- contained in the LICENSE.txt file.
-------------------------------------------------------------------------------
-- Shared Markdown -> HTML/PDF presentation and document-link handling.
function Pandoc(doc)
  doc.meta["toc-title"] = pandoc.MetaString("Contents")
  local pdf = os.getenv("PROTOCOL_SPEC_PDF") == "1"
  local source_dir = os.getenv("PROTOCOL_SPEC_SOURCE_DIR") or "."
  local source_name = os.getenv("PROTOCOL_SPEC_SOURCE_NAME") or ""
  local appended = {}
  local blocks = pandoc.List()
  local skip_contents = false
  local first = true
  for _, block in ipairs(doc.blocks) do
    if block.t == "Header" and block.level == 1 and first then
      first = false
      if not doc.meta.pagetitle then doc.meta.pagetitle = block.content end
      if not doc.meta.title then blocks:insert(block) end
    elseif block.t == "Header" and pandoc.utils.stringify(block.content) == "Contents" then
      skip_contents = true
    elseif skip_contents and block.t == "BulletList" then
      skip_contents = false
    else
      blocks:insert(block)
    end
  end
  if pdf then
    for index, entry in ipairs(doc.meta["pdf-appendices"] or {}) do
      local path = pandoc.utils.stringify(entry)
      local file = assert(io.open(source_dir .. "/" .. path, "r"))
      local appendix = pandoc.read(file:read("*a"), "gfm")
      file:close()
      local first_heading = true
      for _, block in ipairs(appendix.blocks) do
        if block.t == "Header" then
          if first_heading then
            first_heading = false
            appended[path:match("([^/]+)$")] = block.identifier
            block.content = pandoc.Inlines("Appendix " .. string.char(64 + index) .. ". ") .. block.content
          end
          block.level = math.min(block.level + 1, 6)
        end
        blocks:insert(block)
      end
    end
  end
  -- Rule names are semantic headings; the separate ID is quiet reference text.
  -- Keep these local headings out of the chapter-level table of contents.
  for index, block in ipairs(blocks) do
    local following = blocks[index + 1]
    if block.t == "Header" and following and following.t == "Para" then
      for _, inline in ipairs(following.content) do
        if inline.t == "RawInline" and inline.text:match('class="rule%-id"') then
          block.classes:insert("rule-title")
          block.classes:insert("unlisted")
          break
        end
      end
    end
  end
  -- Major chapters and appendices get print page boundaries; local rules flow.
  for _, block in ipairs(blocks) do
    if block.t == "Header" and block.level == 2 then
      local title = pandoc.utils.stringify(block.content)
      if title:match("^%d+%. ") or title:match("^Appendix ") then
        block.classes:insert("major-section")
      end
    end
  end

  -- Keep each table's immediate introduction attached to its first rows.
  -- Tables themselves may split so a long reference does not strand its title.
  for index = #blocks, 2, -1 do
    if blocks[index].t == "Table" and blocks[index - 1].t == "Para" then
      blocks[index - 1] = pandoc.Div(
        {blocks[index - 1]}, pandoc.Attr("", {"table-intro"}))
    end
  end

  -- Group a numbered illustration with its caption and explanatory paragraph.
  -- Preserve the parsed inlines so citations still receive normal link handling.
  local grouped = pandoc.List()
  local index = 1
  while index <= #blocks do
    local block = blocks[index]
    local following = blocks[index + 1]
    local illustration = block.t == "Para" and #block.content == 1
      and block.content[1].t == "Image" and block.content[1] or nil
    local number = illustration and pandoc.utils.stringify(illustration.caption):match("^Figure (%d+)%. ")
    if number and following and following.t == "Para"
      and pandoc.utils.stringify(following.content):match("^Figure " .. number .. " ") then
      grouped:insert(pandoc.RawBlock("html", '<figure class="protocol-figure">'))
      grouped:insert(block)
      grouped:insert(pandoc.RawBlock("html", '<figcaption>'))
      grouped:insert(pandoc.Para(illustration.caption))
      grouped:insert(following)
      grouped:insert(pandoc.RawBlock("html", '</figcaption></figure>'))
      index = index + 2
    else
      grouped:insert(block)
      index = index + 1
    end
  end
  -- Pandoc's title-block abstract slot places the source preamble before the TOC.
  -- Preserve its parsed links and prose rather than duplicating status metadata.
  if doc.meta.title and not doc.meta.abstract then
    local preamble = pandoc.List()
    while grouped[1] and grouped[1].t == "Para" do
      preamble:insert(grouped:remove(1))
    end
    if #preamble > 0 then
      doc.meta.abstract = pandoc.MetaBlocks(preamble)
      doc.meta["abstract-title"] = pandoc.MetaString("")
    end
  end
  doc.blocks = grouped
  return doc:walk({Link = function(link)
    local path, fragment = link.target:match("^([^#]+)(.*)$")
    if path and not path:match("^[%a][%w+.-]*:") and path:match("%.md$") then
      local basename = path:match("([^/]+)$")
      if not pdf then
        link.target = basename:gsub("%.md$", ".html") .. fragment
      elseif appended[basename] then
        link.target = fragment ~= "" and fragment or "#" .. appended[basename]
      elseif basename == source_name then
        link.target = fragment ~= "" and fragment or "#title-block-header"
      else
        -- Editorial companions remain separate; print their link text only.
        return pandoc.Span(link.content)
      end
    end
    return link
  end})
end
