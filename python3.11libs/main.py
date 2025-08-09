import sys
from PyQt6.QtWidgets import QApplication
from ProjectCreator import UI


def main():
    app = QApplication(sys.argv)
    win = UI("/mnt/Projects")
    win.show()
    app.exec()


if __name__ == "__main__":
    main()
