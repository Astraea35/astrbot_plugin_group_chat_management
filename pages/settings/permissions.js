// This page edits operation permissions. Message-review exemptions are configured separately.
export async function renderPermissions(root, api, groupId, toast) {
  const marker = document.createElement("p");
  marker.textContent = "正在读取权限…";
  root.replaceChildren(marker);
  const isGroup = groupId !== "__default__";
  const params = { group_id: groupId };

  function element(tag, text) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
  }

  function section(title) {
    const node = element("details");
    node.append(element("summary", title));
    return node;
  }

  try {
    const [config, grant, supers, blocks] = await Promise.all([
      api.safeGet("config"),
      isGroup && api.safeGet("admin_grant", params),
      isGroup && api.safeGet("super_admin", params),
      isGroup && api.safeGet("admin_block", params),
    ]);
    if (!marker.isConnected) return;
    const content = document.createDocumentFragment();
    const activeSections = new Map();
    const mutate = async (button, path, payload) => {
      button.disabled = true;
      const inputs = [...root.querySelectorAll("input[type=checkbox]")];
      root.querySelectorAll("button,input").forEach((el) => { el.disabled = true; });
      try {
        await api.safePost(path, payload);
        toast("已保存，正在读取权限");
        if (root.contains(button)) {
          const expanded = [...activeSections].filter(([, details]) => details.open).map(([title]) => title);
          await renderPermissions(root, api, groupId, toast);
          root.querySelectorAll("details").forEach((details) => {
            details.open = expanded.includes(details.querySelector("summary").textContent);
          });
        }
      } catch (error) {
        inputs.forEach((input) => { input.checked = input.defaultChecked; });
        toast(error.message, "error");
      } finally {
        if (root.contains(button)) root.querySelectorAll("button,input").forEach((el) => { el.disabled = false; });
      }
    };

    function button(label, handler) {
      const node = element("button", label);
      node.type = "button";
      node.className = "ghost-button";
      node.addEventListener("click", () => handler(node));
      return node;
    }

    function list(title, entries, endpoint, scope) {
      const details = section(title);
      activeSections.set(title, details);
      for (const id of entries) {
        const row = element("p", `${id} `);
        row.append(button("移除", (target) => {
          if (confirm(`确认从${title}移除该用户？`)) return mutate(target, `${endpoint}/remove`, { ...scope, user_id: id });
        }));
        details.append(row);
      }
      if (!entries.length) details.append(element("p", "暂无用户"));
      const input = element("input");
      input.placeholder = "QQ 号或用户 ID";
      input.setAttribute("aria-label", `${title}用户 ID`);
      details.append(input, button("添加", (target) => {
        const id = input.value.trim();
        if (id) return mutate(target, `${endpoint}/add`, { ...scope, user_id: id });
        toast("请输入用户 ID", "error");
      }));
      content.append(details);
    }

    if (isGroup) {
      const title = "群角色授权";
      const details = section(title);
      details.open = true;
      activeSections.set(title, details);
      details.append(element("p", `群主 ${grant.effective.owner ? "有" : "无"}操作权限 · 管理员 ${grant.effective.admin ? "有" : "无"}操作权限（仅按群角色判定，个人名单另有优先级）`));
      const fields = {};
      for (const [key, label] of Object.entries({ enabled: "启用本群授权规则", grant_owner: "授权群主", grant_admin: "授权管理员" })) {
        const row = element("label");
        const input = element("input");
        input.type = "checkbox";
        input.defaultChecked = Boolean(grant.override?.[key] ?? (key !== "enabled"));
        fields[key] = input;
        row.append(input, document.createTextNode(label));
        details.append(row, document.createElement("br"));
      }
      details.append(button("保存角色授权", (target) => mutate(target, "admin_grant/save", {
        ...params, ...Object.fromEntries(Object.entries(fields).map(([key, input]) => [key, input.checked])),
      })));
      if (grant.override) details.append(button("删除本群授权规则", (target) => {
        if (confirm("确认删除本群角色授权规则？")) return mutate(target, "admin_grant/delete", params);
      }));
      content.append(details);
      list("群超管", supers.map(({ user_id }) => user_id), "super_admin", params);
      list("群权限黑名单", blocks.map(({ user_id }) => user_id), "admin_block", params);
    }
    list("插件管理员名单（全局）", config._admin_list || [], "admin", {});
    root.replaceChildren(content);
  } catch (error) {
    if (marker.isConnected) marker.textContent = `权限读取失败：${error.message}`;
  }
}
