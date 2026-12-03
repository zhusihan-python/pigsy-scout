/* Pigsy Scout 工作台渐进增强脚本（禁用 JS 时所有表单均原生可提交）。 */
(function () {
  "use strict";

  var editor = document.querySelector("[data-scout-editor]");
  var stagePanels = document.querySelectorAll(".stage-panel");

  if (stagePanels.length > 0 && editor) {
    document.documentElement.classList.add("js-ready");

    var activateStage = function (stageKey) {
      if (!stageKey) return;
      var target = document.querySelector('.stage-panel[data-stage="' + stageKey + '"]');
      if (!target) return;
      stagePanels.forEach(function (panel) {
        panel.classList.toggle("is-active", panel === target);
      });
      document.querySelectorAll("[data-stage-link]").forEach(function (link) {
        if (link.classList.contains("stage-nav-item")) {
          link.classList.toggle("is-active", link.getAttribute("data-stage-link") === stageKey);
        }
      });
    };

    document.addEventListener("click", function (ev) {
      var link = ev.target.closest("[data-stage-link]");
      if (link && editor.contains(link)) {
        ev.preventDefault();
        activateStage(link.getAttribute("data-stage-link"));
        return;
      }

      var addBtn = ev.target.closest("[data-add-field]");
      if (addBtn) {
        ev.preventDefault();
        var stage = addBtn.getAttribute("data-add-field");
        var tbody = document.querySelector('table[data-handover-table="' + stage + '"] tbody');
        if (!tbody) return;
        var tr = document.createElement("tr");
        tr.className = "handover-field-row";
        tr.innerHTML =
          '<td><input type="text" name="' + stage + '_field_name" value="" placeholder="字段名称（留空则忽略）"></td>' +
          '<td><select name="' + stage + '_field_req"><option value="必填">必填</option><option value="选填" selected>选填</option></select></td>' +
          '<td class="row-del-col"><button type="button" class="btn-icon" data-remove-field title="移除此行">×</button></td>';
        tbody.appendChild(tr);
        var input = tr.querySelector("input");
        if (input) input.focus();
        return;
      }

      var remBtn = ev.target.closest("[data-remove-field]");
      if (remBtn) {
        ev.preventDefault();
        var row = remBtn.closest("tr");
        if (row && row.parentNode && row.parentNode.querySelectorAll("tr").length > 1) {
          row.parentNode.removeChild(row);
        } else if (row) {
          var inp = row.querySelector("input");
          if (inp) inp.value = "";
        }
      }
    });

    // 若浏览器表单验证命中隐藏面板中的必填项，自动切回该阶段显示错误
    editor.addEventListener("invalid", function (ev) {
      var panel = ev.target.closest(".stage-panel");
      if (panel) {
        activateStage(panel.getAttribute("data-stage"));
      }
    }, true);

    // 切换数据源时，文件型字段跟随所选来源的实际端点；非文件型来源留空（留空即继承来源端点）
    var sourceSelect = editor.querySelector("#f-source-id");
    if (sourceSelect) {
      var syncEndpoints = function () {
        var opt = sourceSelect.selectedOptions[0];
        var endpoint = opt ? (opt.getAttribute("data-endpoint") || "") : "";
        var kind = opt ? (opt.getAttribute("data-source-kind") || "") : "";
        editor.querySelectorAll("[data-endpoint-field]").forEach(function (input) {
          var field = input.getAttribute("data-endpoint-field");
          var isFileSource = kind === "replay_file" || kind === "operator_file";
          input.value = isFileSource ? endpoint : "";
          input.placeholder = isFileSource
            ? "留空则使用所选数据源的文件路径"
            : "当前数据源不是文件型来源；留空即可";
        });
        // 论坛：关键词还是上一来源的默认值（没手改）时，换成新来源的默认词；手改过的不动。
        // 保存时服务端会按隐藏域再核对一次，所以没有脚本也能得到所选来源的默认词。
        var kwInput = editor.querySelector("#f-forum-kw");
        if (kwInput) {
          var shown = kwInput.getAttribute("data-default-keywords") || "";
          if (kwInput.value === shown) {
            var fresh = opt ? (opt.getAttribute("data-forum-keywords") || "") : "";
            kwInput.value = fresh;
            kwInput.setAttribute("data-default-keywords", fresh);
            var rendered = editor.querySelector('input[name="forum_keywords_rendered_default"]');
            if (rendered) rendered.value = fresh;
          }
        }
      };
      // 路径 B 按条件发现博主：切换数据源时同步筛选控件的可用状态与权限提示。
      // 只改 disabled / hidden，不改写任何已填写的名称或条件；无脚本时按服务端渲染的初始状态提交，服务端仍会校验。
      var syncCreatorDiscovery = function () {
        var opt = sourceSelect.selectedOptions[0];
        var isYoutube = !!opt && opt.getAttribute("data-youtube-public") === "1";
        var opInput = editor.querySelector('input[name="source_operator_file"]');
        if (opInput) {
          if (isYoutube) {
            opInput.disabled = true;
          } else {
            opInput.disabled = false;
            var ep = (opt && opt.getAttribute("data-endpoint")) || "";
            if (ep && (!opInput.value || opInput.value.indexOf("https://www.googleapis.com/youtube/v3") === 0)) {
              opInput.value = ep;
            }
          }
        }
        var ytBox = editor.querySelector("#youtube-discovery-box");
        if (ytBox) {
          ytBox.hidden = !isYoutube;
          ytBox.querySelectorAll("input, select, textarea, button").forEach(function (el) {
            el.disabled = !isYoutube;
          });
        }
        var box = editor.querySelector("#creator-discovery-box");
        if (!box) return;
        box.hidden = isYoutube;
        var isExport = !!opt && opt.getAttribute("data-discovery") === "1";
        var perms = (opt && opt.getAttribute("data-cd-perms") || "").split(",");
        var allowed = function (field) { return isExport && field !== "" && perms.indexOf(field) !== -1; };
        box.querySelectorAll("[data-cd-field]").forEach(function (el) {
          var field = el.getAttribute("data-cd-field");
          el.disabled = !isExport || (field !== "" && perms.indexOf(field) === -1);
        });
        var preview = box.querySelector('button[name="cd_preview"]');
        if (preview) preview.disabled = !isExport;
        var notice = box.querySelector("[data-cd-notice]");
        if (notice) notice.hidden = isExport;
        box.querySelectorAll("[data-cd-note]").forEach(function (el) {
          el.hidden = !isExport || allowed(el.getAttribute("data-cd-note"));
        });
        box.querySelectorAll("em[data-cd-status]").forEach(function (el) {
          var field = el.getAttribute("data-cd-status");
          el.textContent = allowed(field)
            ? "已授权，可用于筛选"
            : (isExport ? "数据源未授权用于筛选" : "当前数据源不提供博主筛选");
        });
      };
      sourceSelect.addEventListener("change", syncCreatorDiscovery);
      syncCreatorDiscovery();
    }
  }
})();
