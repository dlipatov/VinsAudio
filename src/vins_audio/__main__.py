from multiprocessing import freeze_support

if __name__ == "__main__":
    freeze_support()
    from vins_audio.bootstrap import main

    raise SystemExit(main())
