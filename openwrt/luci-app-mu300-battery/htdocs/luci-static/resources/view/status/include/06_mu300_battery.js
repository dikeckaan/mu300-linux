'use strict';
'require baseclass';
'require rpc';
'require mu300.common as M';

var callStatus = rpc.declare({ object: 'mu300battery', method: 'status' });
var started = false, state = null, busy = false;

function paint() {
    if (!state) return;
    var host = document.getElementById('mud-temps');
    if (!host) return;
    var span = host.querySelector('.mu300-batt-temp');
    var show = state.master && state.show_temp && typeof state.temp === 'number';
    if (!show) {
        if (span && span.parentNode) span.parentNode.removeChild(span);
        return;
    }
    if (!span) {
        span = document.createElement('span');
        span.className = 'mu300-batt-temp';
        host.appendChild(span);
    }
    var t = state.temp / 10;
    span.style.color = M.qCol(t >= 50 ? 'poor' : t >= 45 ? 'fair' : 'good');
    var text = _('Battery') + ' ' + t.toFixed(1) + '°C';
    if (span.textContent !== text) span.textContent = text;
}

function poll() {
    if (busy) return;
    busy = true;
    callStatus().then(function(s) {
        busy = false;
        if (s && !s.error) { state = s; paint(); }
    }).catch(function() { busy = false; });
}

function observe() {
    var host = document.getElementById('mud-temps');
    if (!host) { setTimeout(observe, 500); return; }
    try {
        new MutationObserver(function() { paint(); }).observe(host, { childList: true, subtree: true, characterData: true });
    } catch (e) {}
}

function start() {
    if (started) return;
    started = true;
    poll();
    observe();
    setInterval(poll, 2000);
}

return baseclass.extend({
    load: function() {
        return callStatus().catch(function() { return null; });
    },
    render: function(s) {
        if (s && !s.error) state = s;
        start();
        paint();
        return null;
    }
});
