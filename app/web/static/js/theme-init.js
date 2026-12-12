// theme-init.js：在样式生效前恢复外观设置，避免刷新时闪一下浅色/深色。
(function () {
  try {
    var theme = localStorage.getItem("studyagent_theme");
    if (theme === "light" || theme === "dark") {
      document.documentElement.setAttribute("data-theme", theme);
    }
  } catch (error) {
    /* 隐私模式或存储不可用时保持跟随系统 */
  }
})();