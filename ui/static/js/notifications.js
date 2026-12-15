/**
 * Browser notifications for the legacy templates.
 */
window.PickARecipeNotifications = {
    async requestPermission() {
        if (!('Notification' in window)) return false;
        if (Notification.permission === 'granted') return true;
        if (Notification.permission === 'denied') return false;
        const result = await Notification.requestPermission();
        return result === 'granted';
    },

    notify(title, options = {}) {
        if (!('Notification' in window) || Notification.permission !== 'granted') return;
        try {
            const n = new Notification(title, {
                icon: '/static/icons/icon-192x192.png',
                badge: '/static/icons/icon-128x128.png',
                ...options,
            });
            n.onclick = () => {
                window.focus();
                n.close();
            };
        } catch (e) {
            console.warn('Notification failed', e);
        }
    },

    onJobComplete(recipe) {
        this.notify('Recipe ready!', {
            body: recipe?.name || 'Extraction completed successfully',
            tag: 'job-complete',
        });
    },

    onJobFailed(error) {
        this.notify('Extraction failed', {
            body: error || 'Unknown error',
            tag: 'job-failed',
        });
    },
};
