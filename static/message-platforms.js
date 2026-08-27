// Message-platform configuration panel (P2).
// Renders the Settings → 消息网关 section from GET /api/message-platforms and
// persists changes via POST /api/message-platforms.

var _messagePlatformsLoaded = false;

function _mpT(key, fallback) {
  return (typeof t === 'function') ? (t(key) || fallback) : fallback;
}

// Official brand logos for the supported message channels (inline SVG so the
// panel works offline and matches the real product marks).
var _MP_LOGOS = {
  telegram: {
    bg: '#26A5E4',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#fff" d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/></svg>'
  },
  discord: {
    bg: '#5865F2',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#fff" d="M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189z"/></svg>'
  },
  slack: {
    bg: '#fff',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true">'
      + '<path fill="#E01E5A" d="M5.042 15.165a2.528 2.528 0 0 1-2.52 2.523A2.528 2.528 0 0 1 0 15.165a2.527 2.527 0 0 1 2.522-2.52h2.52v2.52zm1.271 0a2.527 2.527 0 0 1 2.521-2.52 2.527 2.527 0 0 1 2.521 2.52v6.313A2.528 2.528 0 0 1 8.834 24a2.528 2.528 0 0 1-2.521-2.522v-6.313z"/>'
      + '<path fill="#36C5F0" d="M8.834 5.042a2.528 2.528 0 0 1-2.521-2.52A2.528 2.528 0 0 1 8.834 0a2.528 2.528 0 0 1 2.521 2.522v2.52H8.834zm0 1.271a2.528 2.528 0 0 1 2.521 2.521 2.528 2.528 0 0 1-2.521 2.521H2.522A2.528 2.528 0 0 1 0 8.834a2.528 2.528 0 0 1 2.522-2.521h6.312z"/>'
      + '<path fill="#2EB67D" d="M18.956 8.834a2.528 2.528 0 0 1 2.522-2.521A2.528 2.528 0 0 1 24 8.834a2.528 2.528 0 0 1-2.522 2.521h-2.522V8.834zm-1.27 0a2.528 2.528 0 0 1-2.522 2.521 2.527 2.527 0 0 1-2.521-2.521V2.522A2.527 2.527 0 0 1 15.165 0a2.528 2.528 0 0 1 2.522 2.522v6.312z"/>'
      + '<path fill="#ECB22E" d="M15.165 18.956a2.528 2.528 0 0 1 2.522 2.522A2.528 2.528 0 0 1 15.165 24a2.527 2.527 0 0 1-2.521-2.522v-2.522h2.521zm0-1.27a2.527 2.527 0 0 1-2.521-2.522 2.527 2.527 0 0 1 2.521-2.521h6.313A2.528 2.528 0 0 1 24 15.165a2.528 2.528 0 0 1-2.522 2.521h-6.313z"/>'
      + '</svg>'
  },
  dingtalk: {
    bg: '#0089FF',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#fff" d="M11.958 0C5.37 0 0 5.19 0 11.55c0 3.056 1.238 5.826 3.27 7.918.21.216.33.497.33.793v2.663c0 .937 1.05 1.463 1.81.918l1.7-1.222c.33-.24.723-.341 1.112-.297.586.071 1.184.11 1.79.11 6.573 0 11.94-5.19 11.94-11.55S18.53 0 11.958 0Zm5.397 8.056-2.436 4.165c-.19.327-.62.42-.925.2l-1.773-1.283a.307.307 0 0 0-.366-.005L8.64 12.968a.424.424 0 0 1-.548-.075l-.738-.83a.545.545 0 0 1 .045-.75l3.166-2.97a.543.543 0 0 1 .677-.047l2.61 1.77c.18.122.42.112.586-.024l2.516-2.108a.439.439 0 0 1 .598.044.47.47 0 0 1-.157.678Z"/></svg>'
  },
  feishu: {
    bg: '#fff',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true">'
      + '<path fill="#00D6B9" d="M12.9238 12.8029C12.9427 12.784 12.9616 12.7682 12.9806 12.7493C13.0184 12.7146 13.0563 12.6767 13.091 12.6389L13.1667 12.5631L13.397 12.336L14.7315 11.0173L15.0659 10.686C15.129 10.6229 15.1952 10.563 15.2615 10.5031C15.3845 10.3926 15.5076 10.2854 15.6369 10.1813C15.7536 10.0866 15.8767 9.99514 15.9997 9.9068C16.1732 9.78376 16.3499 9.67019 16.5329 9.55977C16.7127 9.45251 16.8957 9.35471 17.085 9.26322C17.2616 9.17804 17.4415 9.09917 17.6276 9.02661C17.7317 8.9856 17.8326 8.94774 17.9399 8.91304C17.9935 8.89411 18.044 8.87834 18.0977 8.86256C17.6276 7.00439 16.7632 5.3008 15.5991 3.84959C15.3719 3.56566 15.0249 3.40161 14.6589 3.40161H5.0084C4.83489 3.40161 4.76233 3.6256 4.90114 3.72656C8.18528 6.13997 10.9236 9.24114 12.9017 12.825C12.908 12.8187 12.9175 12.8124 12.9238 12.8029Z"/>'
      + '<path fill="#3370FF" d="M9.09696 21.2986C14.0815 21.2986 18.4225 18.5476 20.6877 14.4843C20.7666 14.3423 20.8454 14.1972 20.918 14.052C20.8044 14.2729 20.6751 14.4811 20.5394 14.6767C20.4889 14.7461 20.4385 14.8155 20.388 14.8818C20.3217 14.9669 20.2555 15.049 20.1861 15.1278C20.1324 15.1909 20.0757 15.2509 20.0189 15.3108C19.9021 15.4307 19.7823 15.5474 19.6561 15.6547C19.5867 15.7146 19.5141 15.7714 19.4415 15.8282C19.3564 15.8944 19.268 15.9575 19.1797 16.0143C19.1229 16.0522 19.0661 16.09 19.0093 16.1247C18.9494 16.1626 18.8895 16.1973 18.8264 16.232C18.7002 16.3014 18.574 16.3645 18.4446 16.4245C18.3311 16.4749 18.2175 16.5223 18.1008 16.5633C17.9746 16.6106 17.8452 16.6516 17.7159 16.6863C17.5234 16.7399 17.3247 16.7809 17.1259 16.8125C16.9808 16.8346 16.8357 16.8504 16.6874 16.863C16.5328 16.8724 16.3751 16.8787 16.2173 16.8756C16.0438 16.8724 15.8703 16.863 15.6936 16.844C15.5643 16.8314 15.435 16.8125 15.3056 16.7873C15.192 16.7683 15.0785 16.7431 14.9649 16.7178C14.9049 16.7021 14.845 16.6895 14.7851 16.6737C14.6179 16.6295 14.4538 16.5822 14.2898 16.5349C14.2077 16.5096 14.1257 16.4875 14.0437 16.4623C13.9206 16.4245 13.7976 16.3897 13.6777 16.3519C13.5768 16.3203 13.479 16.2888 13.378 16.2572C13.2834 16.2257 13.1887 16.1942 13.0941 16.1626C13.031 16.1405 12.9647 16.1184 12.9016 16.0964C12.8228 16.0711 12.7471 16.0427 12.6682 16.0143C12.6114 15.9954 12.5578 15.9765 12.501 15.9544C12.3906 15.9134 12.2802 15.8755 12.1729 15.8345C12.1098 15.8093 12.0467 15.7872 11.9836 15.7619C11.8984 15.7304 11.8132 15.6957 11.7312 15.6641C11.6429 15.6294 11.5514 15.5947 11.4631 15.5569C11.4063 15.5348 11.3463 15.5096 11.2895 15.4875C11.217 15.4591 11.1476 15.4275 11.075 15.3991C11.0214 15.3771 10.9646 15.3518 10.911 15.3297C10.8542 15.3045 10.7974 15.2793 10.7406 15.254C10.6901 15.2319 10.6428 15.2099 10.5923 15.1878C10.5482 15.1688 10.5008 15.1468 10.4567 15.1278C10.4094 15.1057 10.3652 15.0868 10.3179 15.0647C10.2705 15.0427 10.2232 15.0206 10.1759 14.9985C10.116 14.9701 10.056 14.9417 9.99608 14.9165C9.93299 14.8881 9.87304 14.8565 9.80995 14.8281C9.7437 14.7966 9.67745 14.765 9.6112 14.7303C9.55441 14.7019 9.49762 14.6735 9.44084 14.6483C6.45324 13.1592 3.80321 11.1717 1.54438 8.76145C1.43081 8.64157 1.23206 8.72044 1.23206 8.88449L1.23836 18.0933C1.23836 18.494 1.43712 18.8726 1.77153 19.0934C3.86631 20.4878 6.38699 21.2986 9.09696 21.2986Z"/>'
      + '<path fill="#133C9A" d="M23.7322 9.29488C22.7226 8.79642 21.5838 8.5188 20.3818 8.5188C19.6688 8.5188 18.9747 8.6166 18.3217 8.80273C18.246 8.82481 18.1703 8.8469 18.0977 8.86898C18.0441 8.88476 17.9905 8.90368 17.94 8.91946C17.8359 8.95416 17.7318 8.99202 17.6276 9.03303C17.4447 9.10559 17.2617 9.18446 17.085 9.26964C16.8957 9.36113 16.7128 9.45893 16.5329 9.56619C16.35 9.67345 16.1701 9.79018 15.9998 9.91322C15.8767 10.0016 15.7569 10.093 15.637 10.1877C15.5076 10.2918 15.3846 10.3991 15.2616 10.5095C15.1953 10.5694 15.1322 10.6325 15.066 10.6925L14.7315 11.0206L13.3939 12.3424L13.1636 12.5696L13.0879 12.6453C13.05 12.6831 13.0122 12.7178 12.9775 12.7557C12.9586 12.7746 12.9396 12.7904 12.9207 12.8093C12.8923 12.8377 12.8639 12.863 12.8355 12.8882C12.804 12.9166 12.7724 12.9481 12.7409 12.9765C11.9143 13.7368 10.9931 14.3899 9.99304 14.923C10.053 14.9514 10.1129 14.9798 10.1729 15.0051C10.2202 15.0271 10.2675 15.0492 10.3148 15.0713C10.359 15.0934 10.4063 15.1123 10.4536 15.1344C10.4978 15.1533 10.5451 15.1754 10.5893 15.1943C10.6398 15.2164 10.6871 15.2385 10.7376 15.2606C10.7944 15.2858 10.8511 15.3111 10.9079 15.3363C10.9616 15.3584 11.0184 15.3836 11.072 15.4057C11.1445 15.4373 11.2139 15.4657 11.2865 15.4941C11.3433 15.5193 11.4032 15.5414 11.46 15.5635C11.5484 15.5982 11.6367 15.636 11.7282 15.6707C11.8134 15.7023 11.8954 15.737 11.9806 15.7685C12.0437 15.7938 12.1068 15.8158 12.1699 15.8411C12.2803 15.8821 12.3875 15.9231 12.498 15.961C12.5547 15.9799 12.6084 16.002 12.6652 16.0209C12.744 16.0493 12.8197 16.0745 12.8986 16.1029C12.9617 16.125 13.028 16.1471 13.0911 16.1692C13.1857 16.2007 13.2803 16.2323 13.375 16.2638C13.4728 16.2954 13.5737 16.3269 13.6747 16.3585C13.7977 16.3963 13.9176 16.4342 14.0406 16.4689C14.1227 16.4941 14.2047 16.5162 14.2867 16.5414C14.4508 16.5888 14.618 16.6361 14.782 16.6803C14.842 16.696 14.9019 16.7118 14.9618 16.7244C15.0754 16.7528 15.189 16.7749 15.3026 16.7938C15.4319 16.8159 15.5613 16.8348 15.6906 16.8506C15.8673 16.8695 16.0408 16.8822 16.2143 16.8822C16.372 16.8853 16.5298 16.879 16.6844 16.8695C16.8326 16.8601 16.9778 16.8412 17.1229 16.8191C17.3248 16.7875 17.5204 16.7465 17.7128 16.6929C17.8422 16.6582 17.9715 16.6172 18.0977 16.5698C18.2144 16.5257 18.328 16.4815 18.4416 16.4279C18.5709 16.3679 18.7003 16.3048 18.8233 16.2354C18.8833 16.2007 18.9464 16.166 19.0063 16.1282C19.0631 16.0935 19.1199 16.0556 19.1767 16.0178C19.265 15.9578 19.3533 15.8947 19.4385 15.8316C19.5111 15.7748 19.5836 15.718 19.653 15.6581C19.7792 15.5508 19.8991 15.4341 20.0158 15.3142C20.0726 15.2543 20.1294 15.1943 20.183 15.1313C20.2524 15.0524 20.3187 14.9704 20.3849 14.8852C20.4354 14.8189 20.4859 14.7495 20.5364 14.6801C20.672 14.4845 20.7982 14.2763 20.9118 14.0586L21.0411 13.7999L22.2084 11.4748L22.2053 11.4812C22.5807 10.6578 23.1012 9.91953 23.7322 9.29488Z"/>'
      + '</svg>'
  },
  wecom: {
    bg: '#0082EF',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#fff" d="M8.2 7.5c-.8 0-1.5.7-1.5 1.5s.7 1.5 1.5 1.5 1.5-.7 1.5-1.5-.7-1.5-1.5-1.5Zm7.6 0c-.8 0-1.5.7-1.5 1.5s.7 1.5 1.5 1.5 1.5-.7 1.5-1.5-.7-1.5-1.5-1.5ZM12 4C7.6 4 4 6.8 4 10.3c0 2 1.1 3.8 2.9 5L6 18l2.8-1.4c1 .3 2 .5 3.2.5 4.4 0 8-2.8 8-6.3S16.4 4 12 4Z"/></svg>'
  },
  weixin: {
    bg: '#07C160',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#fff" d="M8.691 2.188C3.891 2.188 0 5.476 0 9.53c0 2.212 1.17 4.203 3.002 5.55a.59.59 0 0 1 .213.665l-.39 1.48c-.019.07-.048.141-.048.213 0 .163.13.295.29.295a.326.326 0 0 0 .167-.054l1.903-1.114a.864.864 0 0 1 .717-.098 10.16 10.16 0 0 0 2.837.403c.276 0 .543-.027.811-.05-.857-2.578.606-4.731 3.246-5.813.163-.066.333-.123.502-.177-.403-3.306-3.852-5.842-8.26-5.842zm-2.64 4.665c.6 0 1.086.48 1.086 1.073 0 .592-.486 1.073-1.086 1.073-.6 0-1.086-.481-1.086-1.073 0-.593.486-1.073 1.086-1.073zm5.59 0c.6 0 1.086.48 1.086 1.073 0 .592-.486 1.073-1.086 1.073-.6 0-1.086-.481-1.086-1.073 0-.593.486-1.073 1.086-1.073zm4.467 2.596c-3.227 0-5.844 2.195-5.844 4.901 0 2.707 2.617 4.902 5.844 4.902.72 0 1.416-.107 2.06-.296a.591.591 0 0 1 .49.067l1.301.762a.334.334 0 0 0 .175.056.291.291 0 0 0 .291-.291c0-.07-.028-.14-.047-.21l-.334-1.268a.588.588 0 0 1 .212-.665C22.83 16.69 24 14.716 24 12.51c0-2.706-2.617-4.901-5.844-4.901zm-2.919 2.914c.524 0 .949.42.949.938a.944.944 0 0 1-.949.938.944.944 0 0 1-.948-.938c0-.518.425-.938.948-.938zm5.837 0c.524 0 .949.42.949.938a.944.944 0 0 1-.949.938.944.944 0 0 1-.948-.938c0-.518.425-.938.948-.938z"/></svg>'
  },
  email: {
    bg: '#64748b',
    svg: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#fff" d="M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4-8 5-8-5V6l8 5 8-5v2z"/></svg>'
  }
};

function _mpLogo(p) {
  var art = _MP_LOGOS[p.id] || _MP_LOGOS.email;
  return '<span class="mp-logo" style="background:' + art.bg + '" aria-hidden="true">' + art.svg + '</span>';
}

function _mpEnabledSourceLabel(status) {
  var on = !!status.enabled;
  if (status.enabled_source === 'env') {
    return on
      ? _mpT('message_platforms_enabled_source_env', 'Enabled by environment variable')
      : _mpT('message_platforms_disabled_source_env', 'Disabled by environment variable');
  }
  if (status.enabled_source === 'yaml') {
    return on
      ? _mpT('message_platforms_enabled_source_yaml', 'Enabled by config.yaml')
      : _mpT('message_platforms_disabled_source_yaml', 'Disabled by config.yaml');
  }
  return on
    ? _mpT('message_platforms_enabled_source_credentials', 'Enabled by configured credentials')
    : _mpT('message_platforms_disabled_source_credentials', 'Disabled — credentials not configured');
}

function _mpToggleTitle(status, envVarName) {
  if (status.enabled_source === 'env') {
    return _mpT('message_platforms_env_controlled_toggle', 'Controlled by {0} — edit the environment variable to change')
      .replace('{0}', envVarName);
  }
  return _mpEnabledSourceLabel(status) + ' · '
    + (status.enabled ? _mpT('message_platforms_disable', 'Disable') : _mpT('message_platforms_enable', 'Enable'));
}

function _mpStateInfo(p) {
  var state = String(p.connected || 'unknown');
  var map = {
    connected: { cls: '#22c55e', label: _mpT('message_platforms_connected', 'Connected') },
    connecting: { cls: '#3b82f6', label: _mpT('message_platforms_connecting', 'Connecting') },
    retrying: { cls: '#f59e0b', label: _mpT('message_platforms_retrying', 'Retrying') },
    fatal: { cls: '#ef4444', label: _mpT('message_platforms_fatal', 'Connection failed') },
    paused: { cls: '#6b7280', label: _mpT('message_platforms_paused', 'Paused') },
    down: { cls: '#6b7280', label: _mpT('message_platforms_gateway_down', 'Gateway not running') },
    unknown: { cls: '#6b7280', label: _mpT('message_platforms_unknown', 'Unknown') }
  };
  var info = map[state] || map.unknown;
  if (!p.configured && state !== 'connected' && state !== 'fatal') {
    info = { cls: '#6b7280', label: _mpT('message_platforms_not_configured', 'Not configured') };
  }
  return info;
}

function _mpFieldInput(field, p) {
  var id = 'mp-' + p.id + '-' + field.key;
  var cls = 'style="width:100%;padding:6px 8px;background:var(--code-bg);color:var(--text);border:1px solid var(--border2);border-radius:6px;font-size:12px"';
  var pwdCls = 'style="flex:1;min-width:0;width:auto;padding:6px 8px;background:var(--code-bg);color:var(--text);border:1px solid var(--border2);border-radius:6px;font-size:12px"';
  var html = '';
  if (field.type === 'password') {
    html += '<div style="display:flex;gap:6px;align-items:center">'
      + '<input type="password" id="' + id + '" data-mp-field="' + esc(field.key) + '" data-mp-secret="1" autocomplete="new-password" '
      + pwdCls + ' placeholder="' + (field.has_value ? _mpT('message_platforms_secret_keep', 'Configured — leave blank to keep') : _mpT('message_platforms_secret_new', 'New value')) + '">'
      + '<button type="button" class="sm-btn" style="font-size:11px;padding:4px 8px;flex-shrink:0" onclick="_mpToggleSecret(\'' + id + '\')">'
      + _mpT('message_platforms_show', 'Show') + '</button>'
      + (field.has_value ? '<button type="button" class="sm-btn" style="font-size:11px;padding:4px 8px;color:var(--error);flex-shrink:0" onclick="_mpClearSecret(\'' + id + '\')">'
        + _mpT('message_platforms_clear', 'Clear') + '</button>' : '')
      + '</div>';
  } else if (field.type === 'textarea') {
    html += '<textarea id="' + id + '" data-mp-field="' + esc(field.key) + '" rows="2" ' + cls + '>' + esc(field.value || '') + '</textarea>';
  } else if (field.type === 'select') {
    html += '<select id="' + id + '" data-mp-field="' + esc(field.key) + '" ' + cls + '>';
    (field.options || []).forEach(function (opt) {
      html += '<option value="' + esc(opt) + '"' + (String(field.value || '') === String(opt) ? ' selected' : '') + '>' + esc(opt) + '</option>';
    });
    html += '</select>';
  } else if (field.type === 'bool') {
    html += '<input type="checkbox" id="' + id + '" data-mp-field="' + esc(field.key) + '" data-mp-bool="1" style="width:15px;height:15px;accent-color:var(--accent)"'
      + (String(field.value) === 'true' ? ' checked' : '') + '>';
  } else {
    html += '<input type="text" id="' + id + '" data-mp-field="' + esc(field.key) + '" ' + cls + ' value="' + esc(field.value || '') + '">';
  }
  return html;
}

function _mpBuildCard(p) {
  var card = document.createElement('div');
  card.className = 'provider-card';
  card.style.cssText = 'border:1px solid var(--border);border-radius:10px;background:var(--surface);padding:12px';
  var state = _mpStateInfo(p);
  var legacy = p.legacy_source
    ? '<span style="margin-left:8px;padding:2px 8px;border-radius:10px;background:rgba(245,158,11,.15);color:#f59e0b;font-size:11px">'
      + _mpT('message_platforms_legacy', 'Legacy config location') + '</span>' : '';
  var envControlled = p.enabled_source === 'env';
  var envVarName = (p.id || '').toUpperCase() + '_ENABLED';
  var header = '<div class="mp-card-header">'
    + '<div class="provider-card-info">'
    + _mpLogo(p)
    + '<span style="font-weight:600;font-size:13px">' + esc(p.label) + '</span>'
    + '<span style="width:8px;height:8px;border-radius:50%;background:' + state.cls + ';display:inline-block"></span>'
    + '<span style="font-size:11px;color:var(--muted)">' + esc(state.label) + '</span>'
    + legacy
    + '</div>'
    + '<label class="mp-toggle" title="' + esc(_mpToggleTitle({ enabled: p.enabled, enabled_source: p.enabled_source }, envVarName)) + '">'
    + '<input type="checkbox" id="mp-' + p.id + '-enabled" data-mp-enabled="1" data-mp-enabled-original="' + (p.enabled ? 'true' : 'false') + '" class="mp-toggle-input"' + (p.enabled ? ' checked' : '') + (envControlled ? ' disabled' : '') + '>'
    + '<span class="mp-toggle-track"><span class="mp-toggle-thumb"></span></span>'
    + '</label>'
    + '</div>';
  var body = '';
  (p.fields || []).forEach(function (field) {
    body += '<div style="margin-bottom:8px">'
      + '<label style="display:block;font-size:11px;color:var(--muted);margin-bottom:4px">'
      + esc(field.label_key ? (_mpT(field.label_key, field.key)) : field.key) + '</label>'
      + _mpFieldInput(field, p)
      + '</div>';
  });
  var migrateBtn = p.legacy_source
    ? '<button type="button" class="sm-btn" style="font-size:11px;padding:5px 10px" onclick="void _mpMigrate()">'
      + _mpT('message_platforms_migrate', 'Migrate legacy config') + '</button>' : '';
  body += '<div style="display:flex;gap:8px;margin-top:10px">'
    + '<button type="button" class="sm-btn" style="font-size:12px;padding:6px 14px;font-weight:600" onclick="void _mpSave(\'' + esc(p.id) + '\')">'
    + _mpT('message_platforms_save', 'Save') + '</button>'
    + migrateBtn
    + '</div>';
  card.innerHTML = header + body;
  var enabledInput = card.querySelector('[data-mp-enabled]');
  if (enabledInput) {
    enabledInput.addEventListener('change', function () {
      void _mpToggleEnabled(p.id, enabledInput);
    });
  }
  return card;
}

async function _mpToggleEnabled(platformId, enabledEl) {
  if (enabledEl.disabled) return;
  var wasEnabled = enabledEl.dataset.mpEnabledOriginal === 'true';
  enabledEl.disabled = true;
  try {
    var res = await api('/api/message-platforms', {
      method: 'POST',
      body: JSON.stringify({ id: platformId, enabled: enabledEl.checked })
    });
    var status = (res && res.platform_status) || {};
    var effective = typeof status.enabled === 'boolean' ? status.enabled : enabledEl.checked;
    enabledEl.checked = effective;
    enabledEl.dataset.mpEnabledOriginal = effective ? 'true' : 'false';
    var toggleEl = enabledEl.closest('.mp-toggle');
    if (toggleEl) {
      toggleEl.title = _mpToggleTitle({
        enabled: effective,
        enabled_source: status.enabled_source
      }, platformId.toUpperCase() + '_ENABLED');
    }
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_saved', 'Saved — restart Gateway to apply.'), 3200);
    }
  } catch (e) {
    enabledEl.checked = wasEnabled;
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_save_failed', 'Save failed') + ': ' + ((e && e.message) || String(e)), 5000, 'error');
    }
  } finally {
    enabledEl.disabled = false;
  }
}

async function loadMessagePlatformsPanel(force) {
  var list = $('messagePlatformsList');
  if (!list) return;
  if (_messagePlatformsLoaded && !force) return;
  _messagePlatformsLoaded = true;
  list.innerHTML = '<div style="text-align:center;padding:24px;color:var(--muted)">'
    + _mpT('loading', 'Loading…') + '</div>';
  try {
    var data = await api('/api/message-platforms');
    var summary = $('messagePlatformsSummary');
    if (summary) {
      var platforms = data.platforms || [];
      var configured = platforms.filter(function (p) { return p.configured; }).length;
      var connected = platforms.filter(function (p) { return p.connected === 'connected'; }).length;
      summary.textContent = _mpT('message_platforms_summary', '{0} configured, {1} connected, Gateway {2}')
        .replace('{0}', configured).replace('{1}', connected)
        .replace('{2}', data.gateway && data.gateway.running ? 'running' : 'not running');
    }
    list.innerHTML = '';
    (data.platforms || []).forEach(function (p) {
      list.appendChild(_mpBuildCard(p));
    });
  } catch (e) {
    list.innerHTML = '<div style="color:var(--error);padding:12px;font-size:13px">'
      + _mpT('message_platforms_load_failed', 'Failed to load message platforms') + ': ' + esc((e && e.message) || String(e)) + '</div>';
  }
}

function _mpToggleSecret(id) {
  var input = $(id);
  if (!input) return;
  var revealed = input.type === 'text';
  input.type = revealed ? 'password' : 'text';
  input.nextElementSibling.textContent = revealed
    ? _mpT('message_platforms_show', 'Show')
    : _mpT('message_platforms_hide', 'Hide');
}

function _mpClearSecret(id) {
  var input = $(id);
  if (!input) return;
  input.value = '';
  input.dataset.mpClear = '1';
  input.placeholder = _mpT('message_platforms_secret_clearing', 'Will be cleared on save');
}

async function _mpSave(platformId) {
  var card = document.querySelector('#mp-' + platformId + '-enabled').closest('.provider-card');
  var enabledEl = $('mp-' + platformId + '-enabled');
  var payload = { id: platformId, fields: {} };
  if (enabledEl) {
    var originalEnabled = enabledEl.dataset.mpEnabledOriginal === 'true';
    if (enabledEl.checked !== originalEnabled) payload.enabled = enabledEl.checked;
  }
  card.querySelectorAll('[data-mp-field]').forEach(function (input) {
    var key = input.dataset.mpField;
    if (input.dataset.mpSecret === '1') {
      if (input.dataset.mpClear === '1') payload.fields[key] = null;
      else if (String(input.value || '').trim()) payload.fields[key] = String(input.value).trim();
    } else if (input.dataset.mpBool === '1') {
      payload.fields[key] = input.checked;
    } else {
      payload.fields[key] = input.value;
    }
  });
  try {
    await api('/api/message-platforms', { method: 'POST', body: JSON.stringify(payload) });
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_saved', 'Saved — restart Gateway to apply.'), 3200);
    }
    await loadMessagePlatformsPanel(true);
  } catch (e) {
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_save_failed', 'Save failed') + ': ' + ((e && e.message) || String(e)), 5000, 'error');
    }
  }
}

async function _mpMigrate() {
  try {
    var dry = await api('/api/message-platforms/migrate', { method: 'POST', body: JSON.stringify({ dry_run: true }) });
    var migrated = dry.migrated || [];
    if (!migrated.length) {
      if (typeof showToast === 'function') showToast(_mpT('message_platforms_nothing_to_migrate', 'Nothing to migrate'), 2000);
      return;
    }
    var conflictNames = Object.keys(dry.conflicts || {}).join(', ') || _mpT('message_platforms_none', 'none');
    var summary = _mpT('message_platforms_migrate_summary', 'Migrate: {0}\nConflicts: {1}\nBackup: {2}')
      .replace('{0}', migrated.join(', '))
      .replace('{1}', conflictNames)
      .replace('{2}', dry.backup || '-');
    if (!confirm(summary)) return;
    var r = await api('/api/message-platforms/migrate', { method: 'POST', body: '{}' });
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_migrated', 'Migrated: ') + (r.migrated || []).join(', ')
        + ' ' + _mpT('message_platforms_backup_at', 'Backup: ') + (r.backup || ''), 4000);
    }
    await loadMessagePlatformsPanel(true);
  } catch (e) {
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_migrate_failed', 'Migration failed') + ': ' + ((e && e.message) || String(e)), 5000, 'error');
    }
  }
}

async function _mpRollback() {
  if (!confirm(_mpT('message_platforms_rollback_confirm', 'Roll back the last migration from config.yaml.bak?'))) return;
  try {
    var r = await api('/api/message-platforms/migrate/rollback', { method: 'POST', body: '{}' });
    if (typeof showToast === 'function') showToast(r.message || _mpT('message_platforms_rolled_back', 'Rolled back'), 3000);
    await loadMessagePlatformsPanel(true);
  } catch (e) {
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_rollback_failed', 'Rollback failed') + ': ' + ((e && e.message) || String(e)), 5000, 'error');
    }
  }
}

if (typeof window !== 'undefined') {
  window.loadMessagePlatformsPanel = loadMessagePlatformsPanel;
  window._mpSave = _mpSave;
  window._mpToggleEnabled = _mpToggleEnabled;
  window._mpMigrate = _mpMigrate;
  window._mpRollback = _mpRollback;
  window._mpToggleSecret = _mpToggleSecret;
  window._mpClearSecret = _mpClearSecret;
}
