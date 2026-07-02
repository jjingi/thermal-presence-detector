const API_BASE = '';
let recording = false;
let readingCount = 0;
let currentCommand = null;

// Function to send a command to the server via POST request
async function sendCommand(command) {
    // Update the command status on the page
    const statusEl = document.getElementById('command-status');
    if (statusEl) {
        statusEl.textContent = `Sending command: ${command}...`;
    }

    try {
        // Send the command to the server
        const response = await fetch(`${API_BASE}/api/command`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ command })
        });

        const data = await response.json();
        // Update the status based on the response
        if (response.ok) {
            if (statusEl) {
                statusEl.textContent = `Command sent: ${command}`;
                statusEl.style.color = '#2ecc71';
            }
        } else {
            if (statusEl) {
                statusEl.textContent = data.detail || 'Invalid command';
                statusEl.style.color = '#e74c3c';
            }
        }
    } catch (error) {
        console.error('Error sending command:', error);
        if (statusEl) {
            statusEl.textContent = 'Error sending command';
            statusEl.style.color = '#e74c3c';
        }
    }
}

function renderHeatmap(pixels) {
    const canvas = document.getElementById('heatmap');
    const ctx = canvas.getContext('2d');
    const cellSize = canvas.width / 8;

    const minTemp = Math.min(...pixels);
    const maxTemp = Math.max(...pixels);
    const range = maxTemp - minTemp || 1;

    for (let row = 0; row < 8; row++) {
        for (let col = 0; col < 8; col++) {
            const temp = pixels[row * 8 + col];
            const norm = (temp - minTemp) / range;
            const r = Math.floor(255 * Math.min(1, norm * 2));
            const g = Math.floor(255 * Math.max(0, (norm - 0.5) * 2));
            const b = Math.floor(255 * (1 - norm));
            ctx.fillStyle = `rgb(${r},${g},${b})`;
            ctx.fillRect(col * cellSize, row * cellSize, cellSize, cellSize);
        }
    }
}

function connectWebSocket() {
    const ws = new WebSocket(`ws://${window.location.host}/ws/live`);

    ws.onopen = () => {
        console.log('WebSocket connected');
    };

    ws.onmessage = (event) => {
        try {
            const message = JSON.parse(event.data);
            if (message.type === 'reading') {
                // Update the current reading display
                document.getElementById('thermistor-value').textContent = message.thermistor.toFixed(1) + '°C';
                document.getElementById('prediction-value').textContent = message.prediction + ' (' + (message.confidence * 100).toFixed(0) + '%)';
                document.getElementById('thermal-value').textContent = message.thermal.toFixed(1) + '°C';
                // If pixel data is included, render the heatmap
                if (message.pixels && message.pixels.length === 64) {
                    renderHeatmap(message.pixels);
                }
                // If we're currently recording, append this reading to the table
                if (recording) {
                    appendReadingRow(message);
                }
            }
        } catch (error) {
            console.error('Error parsing WebSocket message:', error);
        }
    };

    ws.onclose = () => {
        console.log('WebSocket disconnected, reconnecting...');
        setTimeout(connectWebSocket, 5000);
    };

    ws.onerror = (error) => {
        console.error('WebSocket error:', error);
    };
}

function appendReadingRow(message) {
    // Increment the reading count and create a new table row with the reading data
    readingCount++;
    const tbody = document.getElementById('readings-body');
    const tr = document.createElement('tr');
    const pixelsSummary = message.pixels ? message.pixels.map(v => v.toFixed(1)).join(', ') : '';
    tr.innerHTML = `<td>${readingCount}</td><td>${message.mac_address || ''}</td><td>${message.thermistor.toFixed(1)}°C</td><td>${message.prediction}</td><td>${(message.confidence * 100).toFixed(0)}%</td><td>${message.thermal.toFixed(1)}°C</td><td class="pixels-cell">${pixelsSummary}</td>`;
    tbody.appendChild(tr);
    tr.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    if (currentCommand === 'get_one') {
        recording = false;
        currentCommand = null;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    connectWebSocket();
    // Set up event listeners for the command buttons to send the appropriate command to the server when clicked
    document.getElementById('btn-get-one')?.addEventListener('click', () => {
        recording = true;
        currentCommand = 'get_one';
        sendCommand('get_one');
    });
    document.getElementById('btn-start-continuous')?.addEventListener('click', () => {
        recording = true;
        currentCommand = 'start_continuous';
        sendCommand('start_continuous');
    });
    document.getElementById('btn-stop')?.addEventListener('click', () => {
        recording = false;
        currentCommand = null;
        sendCommand('stop');
    });
});
