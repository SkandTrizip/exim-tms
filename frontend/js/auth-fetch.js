(function wrapFetchWithLogin() {
    if (typeof window === 'undefined' || window.fetch.__tmsAuth) return;
    const nativeFetch = window.fetch.bind(window);

    function requestUrl(input) {
        if (typeof input === 'string') return input;
        try {
            return (input && input.url) || '';
        } catch (_) {
            return '';
        }
    }

    function withToken(headers) {
        const next = new Headers(headers || undefined);
        const token = localStorage.getItem('token') || '';
        if (token && !next.has('Authorization')) {
            next.set('Authorization', 'Bearer ' + token);
        }
        return next;
    }

    function wrapped(input, init) {
        const url = requestUrl(input);
        const isLogin = /\/api\/auth\/login/.test(url);

        if (typeof Request !== 'undefined' && input instanceof Request) {
            input = new Request(input, { headers: withToken(input.headers) });
            if (init && init.headers) {
                init = Object.assign({}, init, { headers: withToken(init.headers) });
            }
        } else {
            init = init ? Object.assign({}, init) : {};
            init.headers = withToken(init.headers);
        }

        return nativeFetch(input, init).then(function (res) {
            if (res.status === 401 && !isLogin) {
                try {
                    localStorage.removeItem('isLoggedIn');
                    localStorage.removeItem('token');
                    localStorage.removeItem('user');
                } catch (_) { /* ignore */ }
                if (!/\/login/.test(window.location.pathname || '')) {
                    window.location.href = '/login';
                }
            }
            return res;
        });
    }

    wrapped.__tmsAuth = true;
    window.fetch = wrapped;
})();
