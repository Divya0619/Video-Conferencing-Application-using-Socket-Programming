import sys, socket, threading, pickle, uuid, time, os
import cv2, numpy as np
import pyaudio
from PyQt5 import QtWidgets, QtGui, QtCore
from PyQt5.QtWidgets import QInputDialog, QFileDialog

#Config
SERVER_IP = input("Enter Server IP Address: ").strip()
VIDEO_PORT = 5020
AUDIO_PORT = 6000
CHAT_PORT = 6800
FILE_PORT = 7000
SCREEN_PORT = 7100
HEARTBEAT_PORT = 7200
VIDEO_BUFFER_SIZE = 65535
AUDIO_CHUNK = 1024
AUDIO_RATE = 44100
AUDIO_CHANNELS = 1
AUDIO_FORMAT = pyaudio.paInt16
client_id = str(uuid.uuid4())[:8]

try:
    import mss
    CAPTURE_METHOD = 'mss'
    print("Using mss for screen capture")
except ImportError:
    try:
        from PIL import ImageGrab
        CAPTURE_METHOD = 'pil'
        print("Using PIL.ImageGrab for screen capture")
    except ImportError:
        CAPTURE_METHOD = None
        print("No screen capture library found. Install: pip install mss")

#Username Prompt
tmp_app = QtWidgets.QApplication(sys.argv)
username, ok = QInputDialog.getText(None, "Enter Username", "Your name:")
if not ok or not username.strip():
    username = f"User-{uuid.uuid4().hex[:4]}"
tmp_app.quit()

USERNAME = username.strip()
print(f"Username set to: {USERNAME}")

#Styling
style = """
    QWidget { background-color: #121212; color: #E0E0E0; }
    QLineEdit, QTextEdit, QComboBox {
        background-color: #1E1E1E; color: #E0E0E0; border: 1px solid #333;
    }
    QPushButton {
        background-color: #333; color: #E0E0E0; border-radius: 4px; padding: 4px;
    }
    QPushButton:hover { background-color: #444; }
    QPushButton:checked { background-color: #4CAF50; }
    QLabel { color: #E0E0E0; }
"""

#Main Client
class VideoClient(QtWidgets.QWidget):
    frame_received = QtCore.pyqtSignal(str, QtGui.QPixmap)
    screen_frame_received = QtCore.pyqtSignal(QtGui.QPixmap)
    presenter_changed = QtCore.pyqtSignal(str)
    client_disconnected = QtCore.pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"UDP Video + Audio Conferencing - {USERNAME}")
        self.resize(1100, 700)
        self.setStyleSheet(style)

        # State flags
        self.running = True
        self.is_presenting = False
        self.current_presenter = None
        self.screen_thread = None
        self.muted = False
        self.camera_on = True

        # Client tracking
        self.client_last_seen = {}
        self.CLIENT_TIMEOUT = 5.0

        # PyAudio instance
        self.audio = pyaudio.PyAudio()

        
        # MAIN LAYOUT
        main_layout = QtWidgets.QHBoxLayout()
        self.setLayout(main_layout)

        # Left side - Video grid and Screen share display
        left_widget = QtWidgets.QWidget()
        self.layout = QtWidgets.QVBoxLayout()
        left_widget.setLayout(self.layout)
        main_layout.addWidget(left_widget, stretch=3)

        # Right side - Controls
        right_widget = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout()
        right_widget.setLayout(right_layout)
        main_layout.addWidget(right_widget, stretch=1)

        self.video_labels = {}

        # SCREEN SHARING SECTION
        screen_header = QtWidgets.QHBoxLayout()
        self.screen_title = QtWidgets.QLabel("Screen Share")
        self.screen_title.setStyleSheet("font-size: 14px; font-weight: bold;")
        self.presenter_label = QtWidgets.QLabel("No one is presenting")
        self.presenter_label.setStyleSheet("font-size: 12px; color: #888;")

        screen_header.addWidget(self.screen_title)
        screen_header.addStretch()
        screen_header.addWidget(self.presenter_label)

        self.screen_container = QtWidgets.QWidget()
        screen_container_layout = QtWidgets.QVBoxLayout()
        screen_container_layout.setContentsMargins(10, 10, 10, 10)
        self.screen_container.setLayout(screen_container_layout)

        screen_container_layout.addLayout(screen_header)

        screen_container_layout.addStretch()

        screen_display_h_layout = QtWidgets.QHBoxLayout()
        screen_display_h_layout.addStretch()  

        self.screen_display = QtWidgets.QLabel()
        self.screen_display.setFixedSize(800, 520)
        self.screen_display.setStyleSheet("border: 2px solid #333; background-color: #000;")
        self.screen_display.setAlignment(QtCore.Qt.AlignCenter)
        self.screen_display.setScaledContents(False)
        self.screen_display.setText("No screen being shared")

        screen_display_h_layout.addWidget(self.screen_display)
        screen_display_h_layout.addStretch()

        screen_container_layout.addLayout(screen_display_h_layout)
        screen_container_layout.addStretch()

        self.layout.addWidget(self.screen_container)
        self.screen_container.setVisible(False)
        
        # VIDEO SECTION (Top Left) - Scrollable
        
        # Create a scroll area for the video grid
        self.video_scroll = QtWidgets.QScrollArea()
        self.video_scroll.setWidgetResizable(True)
        self.video_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.video_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)

        # Container widget for the grid
        self.video_container_widget = QtWidgets.QWidget()
        self.video_grid = QtWidgets.QGridLayout()
        self.video_grid.setSpacing(0)
        self.video_grid.setContentsMargins(0, 0, 0, 0)

        # Horizontal layout for screen sharing mode
        self.video_horizontal_layout = QtWidgets.QHBoxLayout()
        self.video_horizontal_layout.setSpacing(5)
        self.video_horizontal_layout.setContentsMargins(0, 0, 0, 0)

        self.video_container_widget.setLayout(self.video_grid)

        self.video_scroll.setWidget(self.video_container_widget)
        self.layout.addWidget(self.video_scroll, stretch=1)

        self.is_screen_sharing = False

        # FILE SECTION (Middle Left)
        
        file_section = QtWidgets.QVBoxLayout()
        file_section.setSpacing(4)

        self.files_label = QtWidgets.QLabel("Files Received:")
        self.files_combo = QtWidgets.QComboBox()
        self.files_combo.addItem("No files available", None)
        self.download_button = QtWidgets.QPushButton("⬇️ Download Selected File")

        # Progress bars
        self.upload_progress = QtWidgets.QProgressBar()
        self.download_progress = QtWidgets.QProgressBar()
        for bar in (self.upload_progress, self.download_progress):
            bar.setMinimum(0)
            bar.setMaximum(100)
            bar.setValue(0)
            bar.setTextVisible(True)
            bar.setVisible(False)
            bar.setStyleSheet("""
                QProgressBar {
                    border: 1px solid #aaa;
                    border-radius: 4px;
                    text-align: center;
                    height: 18px;
                }
                QProgressBar::chunk {
                    background-color: #4CAF50;
                    width: 10px;
                    margin: 0.5px;
                }
            """)

        file_section.addWidget(self.files_label)
        file_section.addWidget(self.files_combo)
        file_section.addWidget(self.download_button)
        file_section.addWidget(self.upload_progress)
        file_section.addWidget(self.download_progress)
        right_layout.addLayout(file_section)

        # CHAT SECTION 
        self.chat_display = QtWidgets.QTextEdit()
        self.chat_display.setReadOnly(True)
        self.chat_display.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)

        self.chat_input = QtWidgets.QLineEdit()
        self.chat_input.setPlaceholderText("Type a message...")

        self.send_button = QtWidgets.QPushButton("Send")
        self.file_button = QtWidgets.QPushButton("Upload File")
        
        input_layout = QtWidgets.QHBoxLayout()
        input_layout.addWidget(self.chat_input)
        input_layout.addWidget(self.send_button)
        input_layout.addWidget(self.file_button)
        right_layout.addWidget(self.chat_display)
        right_layout.addLayout(input_layout, stretch=1)
        
        # Screen sharing controls
        screen_controls = QtWidgets.QHBoxLayout()
        self.start_share_btn = QtWidgets.QPushButton("Start Screen Share")
        self.start_share_btn.setCheckable(True)
        self.start_share_btn.setStyleSheet("""
            QPushButton {
                background-color: #B57EDC;
                color: white;
                font-weight: bold;
                padding: 8px;
            }
            QPushButton:hover { background-color: #9C4EDC; }
            QPushButton:checked {
                background-color: #0D47A1;
            }
        """)
        screen_controls.addWidget(self.start_share_btn)
        right_layout.addLayout(screen_controls)
        
        #Control Buttons
        self.control_layout = QtWidgets.QHBoxLayout()
        self.control_layout.setSpacing(10)

        #Mute/Unmute
        self.mute_button = QtWidgets.QPushButton("Mute")
        self.mute_button.setCheckable(True)
        self.mute_button.clicked.connect(self.toggle_mute)

        #Camera On/Off
        self.camera_button = QtWidgets.QPushButton("Camera Off")
        self.camera_button.setCheckable(True)
        self.camera_button.clicked.connect(self.toggle_camera)

        #End Call Button
        self.end_call_button = QtWidgets.QPushButton("End Call")
        self.end_call_button.setFixedHeight(40)
        self.end_call_button.setStyleSheet("""
            QPushButton {
                background-color:#F48FB1;
                color: white;
                font-weight: bold;
                border-radius: 10px;
                padding: 8px 20px;
                font-size: 14px;
            }
            QPushButton:hover {
                background-color: #C2185B;
            }
        """)
        self.end_call_button.clicked.connect(self.end_call)

        # Style for mute/camera buttons
        for btn in [self.mute_button, self.camera_button]:
            btn.setFixedSize(120,40)
            btn.setStyleSheet("""
                QPushButton {
                    background-color:#F48FB1;
                    color: white;
                    font-weight: bold;
                    border-radius: 10px;
                    padding: 8px 20px;
                }
                QPushButton:hover {
                    background-color: #C2185B;
                }
                QPushButton:checked {
                    background-color: #0D47A1;
                }
            """)

        self.control_layout.addWidget(self.mute_button)
        self.control_layout.addWidget(self.camera_button)
        self.control_layout.addWidget(self.end_call_button)
        right_layout.addLayout(self.control_layout)

        # SOCKET SETUP
        self.setup_sockets()

        # SIGNALS
        self.send_button.clicked.connect(self.send_chat_message)
        self.chat_input.returnPressed.connect(self.send_chat_message)
        self.file_button.clicked.connect(self.send_file_dialog)
        self.files_combo.currentIndexChanged.connect(self.handle_file_selection)
        self.download_button.clicked.connect(self.download_selected_file)
        self.frame_received.connect(self.update_label)
        self.screen_frame_received.connect(self.update_screen_display)
        self.presenter_changed.connect(self.update_presenter_label)
        self.start_share_btn.clicked.connect(self.toggle_screen_share)
        self.client_disconnected.connect(self.remove_client_video)
        
        # THREADS
        threading.Thread(target=self.receive_chat_messages, daemon=True).start()
        threading.Thread(target=self.listen_file_notifications, daemon=True).start()
        threading.Thread(target=self.send_video, daemon=True).start()
        threading.Thread(target=self.receive_video, daemon=True).start()
        threading.Thread(target=self.send_audio, daemon=True).start()
        threading.Thread(target=self.receive_audio, daemon=True).start()
        threading.Thread(target=self.receive_screen_share, daemon=True).start()
        threading.Thread(target=self.send_heartbeat, daemon=True).start()
        threading.Thread(target=self.check_client_timeouts, daemon=True).start()
    
    # SOCKET INITIALIZATION
    
    def setup_sockets(self):
        # Video socket
        self.video_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.video_sock.bind(('', 0))

        # Audio socket
        self.audio_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.audio_sock.bind(('', 0))
        self.audio_recv_port = self.audio_sock.getsockname()[1]

        # Chat socket
        self.chat_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.chat_sock.connect((SERVER_IP, CHAT_PORT))
            print("Connected to chat server")
        except Exception as e:
            print("Chat connection failed:", e)

        # File socket
        self.file_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.file_sock.connect((SERVER_IP, FILE_PORT))
            print("Connected to file server")
        except Exception as e:
            print("File server connection failed:", e)

        # Heartbeat socket
        self.heartbeat_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        # Screen share socket (TCP for reliability)
        self.screen_sock = None

        self.available_files = {}

    # HEARTBEAT & CLIENT CLEANUP
    def send_heartbeat(self):
        """Send heartbeat to server every 2 seconds"""
        while self.running:
            try:
                heartbeat_msg = pickle.dumps(("HEARTBEAT", client_id, USERNAME))
                self.heartbeat_sock.sendto(heartbeat_msg, (SERVER_IP, HEARTBEAT_PORT))
                time.sleep(2)
            except Exception as e:
                if self.running:
                    print(f"Heartbeat send error: {e}")
                break
        print(" Heartbeat thread stopped")

    def check_client_timeouts(self):
        """Check for clients that haven't sent video in a while"""
        while self.running:
            current_time = time.time()
            disconnected = []
            
            for cid, last_seen in list(self.client_last_seen.items()):
                if current_time - last_seen > self.CLIENT_TIMEOUT:
                    disconnected.append(cid)
            
            for cid in disconnected:
                self.client_disconnected.emit(cid)
                if cid in self.client_last_seen:
                    del self.client_last_seen[cid]
            
            time.sleep(1)
        print("Timeout checker thread stopped")

    @QtCore.pyqtSlot(str)
    def remove_client_video(self, sender_id):
        """Remove a client's video label"""
        if not self.running:
            return
            
        if sender_id in self.video_labels:
            label = self.video_labels[sender_id]
            self.video_grid.removeWidget(label)
            label.deleteLater()
            del self.video_labels[sender_id]
            
            # Reorganize grid
            for i, (cid, lbl) in enumerate(self.video_labels.items()):
                row, col = divmod(i, 2)
                self.video_grid.addWidget(lbl, row, col)
            
            print(f"Removed video for client {sender_id}")

    # END CALL
    def end_call(self):
        """Properly disconnect from the conference"""
        reply = QtWidgets.QMessageBox.question(
            self, "End Call",
            "Are you sure you want to end the call?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        
        if reply == QtWidgets.QMessageBox.Yes:
            self.setEnabled(False)
            self.cleanup_and_close()

    def cleanup_and_close(self):
        """Clean up all connections and close"""
        print("Disconnecting...")
        
        self.running = False
        
        if self.is_presenting:
            try:
                self.stop_screen_share()
            except:
                pass
        
        try:
            disconnect_msg = pickle.dumps(("DISCONNECT", client_id, USERNAME))
            self.video_sock.sendto(disconnect_msg, (SERVER_IP, VIDEO_PORT))
        except:
            pass
        
        print("Closing sockets...")
        sockets_to_close = [
            ('video', self.video_sock),
            ('audio', self.audio_sock),
            ('chat', self.chat_sock),
            ('file', self.file_sock),
            ('heartbeat', self.heartbeat_sock)
        ]
        
        for name, sock in sockets_to_close:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except:
                pass
            try:
                sock.close()
            except:
                pass
        
        try:
            self.audio.terminate()
        except:
            pass
        
        print("Disconnected successfully")
        
        import os
        os._exit(0)
        
    # SCREEN SHARING
    def toggle_screen_share(self):
        if not self.is_presenting:
            self.start_screen_share()
        else:
            self.stop_screen_share()

    def start_screen_share(self):
        """Start screen sharing"""
        if CAPTURE_METHOD != 'mss':
            QtWidgets.QMessageBox.critical(
                self, "Missing Library",
                "Screen capture requires mss library.\nInstall with: pip install mss"
            )
            return

        try:
            self.screen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.screen_sock.connect((SERVER_IP, SCREEN_PORT))

            start_msg = f"START_SHARE:{USERNAME}:{client_id}".encode()
            self.screen_sock.sendall(start_msg)

            response = self.screen_sock.recv(1024).decode()
            if response == "OK":
                self.is_presenting = True
                self.current_presenter = USERNAME
                self.start_share_btn.setText("Stop Screen Share")
                self.start_share_btn.setChecked(True)

                self.screen_thread = threading.Thread(target=self.capture_and_send_screen, daemon=True)
                self.screen_thread.start()

                self.chat_display.append("<i><font color='green'>You are now presenting</font></i>")
            elif response.startswith("BUSY"):
                QtWidgets.QMessageBox.warning(
                    self, "Already Presenting",
                    f"Someone else is currently presenting. Please wait for them to finish."
                )
                self.screen_sock.close()
                self.screen_sock = None

        except Exception as e:
            print(f"Failed to start screen share: {e}")
            QtWidgets.QMessageBox.critical(
                self, "Connection Error",
                f"Could not connect to screen share server: {e}"
            )
            if self.screen_sock:
                self.screen_sock.close()
                self.screen_sock = None

    def stop_screen_share(self):
        """Stop screen sharing"""
        try:
            if self.screen_sock:
                stop_msg = "STOP_SHARE".encode()
                self.screen_sock.sendall(stop_msg)
                self.screen_sock.close()
                self.screen_sock = None

            self.is_presenting = False
            self.start_share_btn.setText("Start Screen Share")
            self.start_share_btn.setChecked(False)
            self.chat_display.append("<i><font color='orange'>You stopped presenting</font></i>")

        except Exception as e:
            print(f"Error stopping screen share: {e}")

    def capture_and_send_screen(self):
        """Capture screen and send to server using mss"""
        print("Starting screen capture with mss...")

        with mss.mss() as sct:
            monitor = sct.monitors[1]

            while self.is_presenting and self.screen_sock and self.running:
                try:
                    screenshot = sct.grab(monitor)
                    frame = np.array(screenshot)
                    frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

                    height, width = frame.shape[:2]
                    max_width = 1280
                    if width > max_width:
                        scale = max_width / width
                        new_width = max_width
                        new_height = int(height * scale)
                        frame = cv2.resize(frame, (new_width, new_height))

                    _, compressed = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                    data = compressed.tobytes()

                    size = len(data)
                    self.screen_sock.sendall(size.to_bytes(4, 'big'))
                    self.screen_sock.sendall(data)

                    time.sleep(0.1)

                except Exception as e:
                    print(f"Screen capture error: {e}")
                    self.is_presenting = False
                    break

        print("Screen capture stopped")

    def receive_screen_share(self):
        """Receive screen share from server"""
        while self.running:
            try:
                recv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                recv_sock.settimeout(2.0)
                recv_sock.connect((SERVER_IP, SCREEN_PORT))

                recv_sock.sendall(f"RECEIVE:{client_id}".encode())

                while self.running:
                    try:
                        size_data = self.recv_exact(recv_sock, 4)
                        if not size_data:
                            break

                        size = int.from_bytes(size_data, 'big')

                        if size == 0:
                            self.presenter_changed.emit("")
                            self.screen_frame_received.emit(QtGui.QPixmap())
                            time.sleep(1)
                            continue
                        elif size == 1:
                            presenter_name = recv_sock.recv(1024).decode()
                            self.presenter_changed.emit(presenter_name)
                            continue

                        frame_data = self.recv_exact(recv_sock, size)
                        if not frame_data:
                            break

                        nparr = np.frombuffer(frame_data, np.uint8)
                        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

                        if frame is not None:
                            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                            h, w, ch = frame_rgb.shape
                            bytes_per_line = ch * w
                            qimg = QtGui.QImage(frame_rgb.data, w, h, bytes_per_line, QtGui.QImage.Format_RGB888)
                            pixmap = QtGui.QPixmap.fromImage(qimg)
                            self.screen_frame_received.emit(pixmap)
                    except socket.timeout:
                        if not self.running:
                            break
                        continue
                    except Exception as e:
                        if not self.running:
                            break
                        raise

                recv_sock.close()
            except Exception as e:
                if self.running:
                    print(f"Screen receive error: {e}")
                    time.sleep(2)
                else:
                    break
        print("Screen receive thread stopped")

    def recv_exact(self, sock, size):
        """Receive exact number of bytes"""
        data = b''
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                return None
            data += chunk
        return data

    @QtCore.pyqtSlot(QtGui.QPixmap)
    def update_screen_display(self, pixmap):
        """Update the screen share display"""
        if pixmap.isNull():
            self.screen_display.setText("No screen being shared")
            self.screen_display.setPixmap(QtGui.QPixmap())
        else:
            scaled = pixmap.scaled(
                self.screen_display.size(),
                QtCore.Qt.KeepAspectRatio,
                QtCore.Qt.SmoothTransformation
            )
            self.screen_display.setPixmap(scaled)

    @QtCore.pyqtSlot(str)
    def update_presenter_label(self, presenter_name):
        if presenter_name:
            self.presenter_label.setText(f"Presenting: {presenter_name}")
            self.presenter_label.setStyleSheet("font-size: 12px; color: #4CAF50;")
            self.screen_container.setVisible(True)
            if presenter_name != USERNAME:
                self.start_share_btn.setEnabled(False)
        else:
            self.presenter_label.setText("No one is presenting")
            self.presenter_label.setStyleSheet("font-size: 12px; color: #888;")
            self.screen_container.setVisible(False)
            self.start_share_btn.setEnabled(True)
            
    # VIDEO HANDLING
    def switch_to_horizontal_layout(self):
        """Switch video labels to horizontal layout for screen sharing"""
        if self.is_screen_sharing:
            return
        
        self.is_screen_sharing = True
        
        # Remove all widgets from grid
        for sender_id, lbl in self.video_labels.items():
            self.video_grid.removeWidget(lbl)
        
        # Clear the current layout
        QtWidgets.QWidget().setLayout(self.video_container_widget.layout())
        
        # Set horizontal layout
        self.video_container_widget.setLayout(self.video_horizontal_layout)
        
        # Add all labels to horizontal layout with smaller size
        for sender_id, lbl in self.video_labels.items():
            lbl.setFixedSize(200, int(200 * 9 / 16))  # Smaller size for horizontal row
            self.video_horizontal_layout.addWidget(lbl)
        
        # Update scroll policies for horizontal scrolling
        self.video_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.video_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)

    def switch_to_grid_layout(self):
        """Switch video labels back to grid layout"""
        if not self.is_screen_sharing:
            return
        
        self.is_screen_sharing = False
        
        # Remove all widgets from horizontal layout
        for sender_id, lbl in self.video_labels.items():
            self.video_horizontal_layout.removeWidget(lbl)
        
        # Clear the current layout
        QtWidgets.QWidget().setLayout(self.video_container_widget.layout())
        
        # Set grid layout
        self.video_container_widget.setLayout(self.video_grid)
        
        # Re-add all labels to grid with original size
        for idx, (sender_id, lbl) in enumerate(self.video_labels.items()):
            lbl.setFixedSize(320, int(320 * 9 / 16))  # Original size
            row, col = divmod(idx, 2)
            
            # If last one is alone in a row → center it
            if len(self.video_labels) % 2 == 1 and idx == len(self.video_labels) - 1:
                self.video_grid.addWidget(lbl, row, 0, 1, 2)  # span 2 columns
                self.video_grid.setAlignment(lbl, QtCore.Qt.AlignHCenter)
            else:
                self.video_grid.addWidget(lbl, row, col)
        
        # Update scroll policies for vertical scrolling
        self.video_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.video_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)

    def update_label(self, sender_id, pixmap):
        self.client_last_seen[sender_id] = time.time()

        if sender_id not in self.video_labels:
            lbl = QtWidgets.QLabel()
            lbl.setStyleSheet("border: 1px solid gray; background-color: #000;")
            lbl.setAlignment(QtCore.Qt.AlignCenter)
            self.video_labels[sender_id] = lbl
            
            if self.is_screen_sharing:
                # Add to horizontal layout
                lbl.setFixedSize(200, int(200 * 9 / 16))
                self.video_horizontal_layout.addWidget(lbl)
            else:
                # Add to grid layout
                lbl.setFixedSize(500, int(500 * 9 / 16))
                index = len(self.video_labels) - 1
                row, col = divmod(index, 2)

                # If last one is alone in a row → center it
                if len(self.video_labels) % 2 == 1 and len(self.video_labels) != 1:
                    self.video_grid.addWidget(lbl, row, 0, 1, 2)  # span 2 columns
                    self.video_grid.setAlignment(lbl, QtCore.Qt.AlignHCenter)
                else:
                    self.video_grid.addWidget(lbl, row, col)

        # update image
        lbl = self.video_labels[sender_id]
        lbl.setPixmap(
            pixmap.scaled(
                lbl.size(),
                QtCore.Qt.KeepAspectRatioByExpanding,
                QtCore.Qt.SmoothTransformation,
            )
        )

    def send_video(self):
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            print("Cannot open webcam")
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)

        while self.running:
            try:
                if self.camera_on:
                    ret, frame = cap.read()
                    if not ret:
                        continue
                    frame = cv2.resize(frame, (320, 240))
                else:
                    frame = np.zeros((240, 320, 3), dtype=np.uint8)

                _, compressed = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 50])
                packet = pickle.dumps((client_id, compressed))
                self.video_sock.sendto(packet, (SERVER_IP, VIDEO_PORT))

                frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                qimg = QtGui.QImage(frame_rgb.data, frame_rgb.shape[1], frame_rgb.shape[0],
                                    frame_rgb.shape[1]*3, QtGui.QImage.Format_RGB888)
                self.frame_received.emit(client_id, QtGui.QPixmap.fromImage(qimg))
                time.sleep(0.03)
            except Exception as e:
                if self.running:
                    print(f"Video send error: {e}")
                break
        
        cap.release()
        print("Video thread stopped")

    def receive_video(self):
        while self.running:
            try:
                self.video_sock.settimeout(1.0)
                data, _ = self.video_sock.recvfrom(VIDEO_BUFFER_SIZE)
                sender_id, compressed = pickle.loads(data)
                if sender_id == client_id:
                    continue
                frame = cv2.imdecode(compressed, cv2.IMREAD_COLOR)
                if frame is None:
                    continue
                frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                qimg = QtGui.QImage(frame_rgb.data, frame_rgb.shape[1], frame_rgb.shape[0],
                                    frame_rgb.shape[1]*3, QtGui.QImage.Format_RGB888)
                self.frame_received.emit(sender_id, QtGui.QPixmap.fromImage(qimg))
            except socket.timeout:
                continue
            except Exception as e:
                if self.running:
                    continue
                break
        print("Video receive thread stopped")

    # AUDIO HANDLING 
    def send_audio(self):
        try:
            stream = self.audio.open(
                format=AUDIO_FORMAT,
                channels=AUDIO_CHANNELS,
                rate=AUDIO_RATE,
                input=True,
                frames_per_buffer=AUDIO_CHUNK
            )
            
            while self.running:
                if self.muted:
                    time.sleep(0.01)
                    continue
                    
                try:
                    data = stream.read(AUDIO_CHUNK, exception_on_overflow=False)
                    packet = pickle.dumps((client_id, data, self.audio_recv_port))
                    self.audio_sock.sendto(packet, (SERVER_IP, AUDIO_PORT))
                except Exception as e:
                    if self.running:
                        continue
                    break
            
            stream.stop_stream()
            stream.close()
        except Exception as e:
            if self.running:
                print(f"Audio send error: {e}")
        print("Audio send thread stopped")

    def receive_audio(self):
        try:
            stream = self.audio.open(
                format=AUDIO_FORMAT,
                channels=AUDIO_CHANNELS,
                rate=AUDIO_RATE,
                output=True,
                frames_per_buffer=AUDIO_CHUNK
            )
            
            self.audio_sock.settimeout(1.0)
            while self.running:
                try:
                    data, _ = self.audio_sock.recvfrom(AUDIO_CHUNK * 4)
                    if not data:
                        continue
                    stream.write(data, AUDIO_CHUNK)
                except socket.timeout:
                    continue
                except Exception as e:
                    if not self.running:
                        break
                    continue
            
            stream.stop_stream()
            stream.close()
        except Exception as e:
            if self.running:
                print(f"Audio receive error: {e}")
        print("🔊 Audio receive thread stopped")

    # CHAT HANDLING
    def send_chat_message(self):
        message = self.chat_input.text().strip()
        if not message:
            return
        full_msg = f"[{USERNAME}] {message}"
        try:
            self.chat_sock.sendall(full_msg.encode())
            self.chat_display.append(f"<b>You:</b> {message}")
            self.chat_input.clear()
        except Exception as e:
            self.chat_display.append(f"<font color='red'>Send failed: {e}</font>")

    def receive_chat_messages(self):
        while self.running:
            try:
                self.chat_sock.settimeout(1.0)
                data = self.chat_sock.recv(4096)
                if not data:
                    break
                msg = data.decode(errors='ignore')
                if msg.startswith("[SYSTEM]"):
                    msg = f"<i><font color='gray'>{msg}</font></i>"
                elif not msg.startswith(f"[{USERNAME}]"):
                    msg = f"<font color='#FFFFFF'>{msg}</font>"
                QtCore.QMetaObject.invokeMethod(
                    self.chat_display, "append",
                    QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(str, msg)
                )
            except socket.timeout:
                continue
            except Exception as e:
                if self.running:
                    break
        print("Chat receive thread stopped")

    # FILE HANDLING
    @QtCore.pyqtSlot()
    def update_file_dropdown(self):
        self.files_combo.blockSignals(True)
        self.files_combo.clear()
        if not self.available_files:
            self.files_combo.addItem("No files available", None)
        else:
            for filename, size in self.available_files.items():
                self.files_combo.addItem(f"{filename} ({size} bytes)", filename)
        self.files_combo.blockSignals(False)

    def handle_file_selection(self, index):
        if index < 0:
            return
        data = self.files_combo.itemData(index)
        if data is None:
            return
        filename = data
        filesize = self.available_files.get(filename, 0)

        reply = QtWidgets.QMessageBox.question(
            self, "Download File",
            f"Do you want to download '{filename}' ({filesize} bytes)?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
        )
        if reply == QtWidgets.QMessageBox.Yes:
            savepath, _ = QtWidgets.QFileDialog.getSaveFileName(self, f"Save {filename} as", filename)
            if savepath:
                threading.Thread(target=self.download_file_with_progress,
                                 args=(filename, savepath), daemon=True).start()

    def send_file_dialog(self):
        filepath, _ = QFileDialog.getOpenFileName(self, "Select file to send")
        if filepath:
            try:
                self.file_sock.sendall(b"")
            except Exception:
                try: self.file_sock.close()
                except: pass
                self.file_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.file_sock.connect((SERVER_IP, FILE_PORT))
            self.send_file(filepath)

    def send_file(self, filepath):
        try:
            filesize = os.path.getsize(filepath)
            filename = os.path.basename(filepath)
            header = f"FILE_SEND:{filename}:{filesize}".encode()
            self.file_sock.sendall(header)

            QtCore.QTimer.singleShot(0, lambda: self.upload_progress.setVisible(True))
            QtCore.QTimer.singleShot(0, lambda: self.upload_progress.setValue(0))
            QtCore.QTimer.singleShot(0, lambda: self.upload_progress.setFormat(f"Uploading {filename} - 0 KB"))

            sent = 0
            with open(filepath, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    self.file_sock.sendall(chunk)
                    sent += len(chunk)
                    percent = int((sent / filesize) * 100)
                    kb = sent / 1024.0
                    QtCore.QTimer.singleShot(0, lambda p=percent, k=kb: (
                        self.upload_progress.setValue(p),
                        self.upload_progress.setFormat(f"Uploading {filename} - {k:.1f} KB ({p}%)")
                    ))
                    QtWidgets.QApplication.processEvents()

            def finish_upload():
                self.upload_progress.setVisible(False)
                QtWidgets.QMessageBox.information(self, "Upload Complete", f"{filename} uploaded successfully!")
            QtCore.QTimer.singleShot(0, finish_upload)

        except Exception as e:
            print(f"[ERROR] File send failed: {e}")
            QtCore.QTimer.singleShot(0, lambda: self.upload_progress.setVisible(False))

    def listen_file_notifications(self):
        while self.running:
            try:
                msg = self.file_sock.recv(1024)
                if not msg:
                    time.sleep(0.1)
                    continue
                text = msg.decode(errors="ignore")
                if text.startswith("FILE_NOTIFY"):
                    _, filename, filesize = text.strip().split(":")
                    filesize = int(filesize)
                    print(f"[INFO] New file available: {filename} ({filesize} bytes)")
                    self.available_files[filename] = filesize
                    QtCore.QMetaObject.invokeMethod(self, "update_file_dropdown", QtCore.Qt.QueuedConnection)
            except Exception as e:
                if self.running:
                    print(f"[FILE_NOTIFY ERROR] {e}")
                time.sleep(1)

    def download_selected_file(self):
        selection = self.files_combo.currentText()
        if not selection or "(" not in selection:
            QtWidgets.QMessageBox.warning(self, "No file selected", "Please select a file to download.")
            return
        filename = selection.split(" (")[0].strip()
        savepath, _ = QtWidgets.QFileDialog.getSaveFileName(self, f"Save {filename} as", filename)
        if not savepath:
            return
        threading.Thread(target=self.download_file_with_progress, args=(filename, savepath), daemon=True).start()

    def download_file_with_progress(self, filename, savepath):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect((SERVER_IP, FILE_PORT))
            s.sendall(f"FILE_REQUEST:{filename}".encode())
            filesize = self.available_files.get(filename, 0)

            QtCore.QTimer.singleShot(0, lambda: self.download_progress.setVisible(True))
            QtCore.QTimer.singleShot(0, lambda: self.download_progress.setValue(0))
            QtCore.QTimer.singleShot(0, lambda: self.download_progress.setFormat(f"Downloading {filename} - 0 KB"))

            received = 0
            with open(savepath, "wb") as f:
                while True:
                    data = s.recv(4096)
                    if not data:
                        break
                    f.write(data)
                    received += len(data)
                    percent = int((received / filesize) * 100) if filesize else 0
                    kb = received / 1024.0
                    QtCore.QTimer.singleShot(0, lambda p=percent, k=kb: (
                        self.download_progress.setValue(p),
                        self.download_progress.setFormat(f"Downloading {filename} - {k:.1f} KB ({p}%)")
                    ))
                    QtWidgets.QApplication.processEvents()
            s.close()

            def finish_download():
                self.download_progress.setVisible(False)
                QtWidgets.QMessageBox.information(self, "Download Complete", f"{filename} downloaded successfully!")
            QtCore.QTimer.singleShot(0, finish_download)

        except Exception as e:
            print(f"[ERROR] File download failed: {e}")
            QtCore.QTimer.singleShot(0, lambda: self.download_progress.setVisible(False))

    def toggle_mute(self):
        self.muted = not self.muted
        if self.muted:
            self.mute_button.setText("Unmute")
            print("Microphone muted")
        else:
            self.mute_button.setText("Mute")
            print("Microphone unmuted")

    def toggle_camera(self):
        self.camera_on = not self.camera_on
        if self.camera_on:
            self.camera_button.setText("Camera Off")
            print("Camera turned ON")
        else:
            self.camera_button.setText("Camera on")
            print("Camera turned OFF")

    def closeEvent(self, event):
        if self.running:
            self.cleanup_and_close()
        event.accept()

# MAIN
if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    client = VideoClient()
    client.show()
    sys.exit(app.exec_())